"""Command-line entry point for the local experiment."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import logging
import sqlite3
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4

import yaml

from .data import build_embeddings, discover_datasets, discover_model, inspect_model, load_articles
from .replay import corpus_digest, run_replay
from .storage import DEFAULT_DB, Reader, Writer

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUTPUTS = ROOT / "outputs/news_event_streaming"
METHODS = {
    "p0": ("agglo_window", "AggloWindow"),
    "p1": ("ustory", "UStory"),
    "p2": ("newslens", "NewsLens"),
    "p3": ("dbstream", "DBStream"),
    "p4": ("cambi", "Cambi"),
}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    def source_flags(command):
        command.add_argument("--dataset", nargs="+", type=Path, metavar="JSONL")
        command.add_argument("--model", type=Path)

    def db_flag(command):
        command.add_argument("--db", type=Path, default=ROOT / DEFAULT_DB)

    def replay_flags(command):
        db_flag(command)
        command.add_argument("--cache", type=Path)
        command.add_argument("--max-cycles", type=int, help="Số chu kỳ REPLAY mới tối đa, ngoài INIT")

    inspect = commands.add_parser("inspect-data")
    source_flags(inspect)
    encode = commands.add_parser("build-embeddings")
    source_flags(encode)
    encode.add_argument("--cache", type=Path, default=OUTPUTS / "embeddings.sqlite3")
    encode.add_argument("--batch-size", type=int, default=32)
    encode.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    encode.add_argument("--limit", type=int, help="Chỉ encode prefix để kiểm tra inference")

    run = commands.add_parser("run")
    run.add_argument("--method", required=True, choices=METHODS)
    run.add_argument("--run-id")
    run.add_argument("--config", type=Path, help="YAML riêng cho phương pháp")
    run.add_argument("--set", action="append", default=[], metavar="NAME=VALUE")
    all_methods = commands.add_parser("run-all")
    for command in (run, all_methods):
        source_flags(command)
        replay_flags(command)
        command.add_argument("--common-config", type=Path, default=HERE / "configs/common.yaml")
        command.add_argument("--init-size", type=int)
        command.add_argument("--article-limit", type=int, help="Chỉ dùng prefix để smoke test")

    resume = commands.add_parser("resume")
    source_flags(resume)
    replay_flags(resume)
    resume.add_argument("--run-id", required=True)

    export = commands.add_parser("export")
    db_flag(export)
    export.add_argument("--run-id", required=True)
    export.add_argument("--cycle", required=True, type=int)
    export.add_argument("--cluster-id")
    export.add_argument("--output", required=True, type=Path)

    dashboard = commands.add_parser("dashboard")
    db_flag(dashboard)
    dashboard.add_argument("--port", type=int, default=8501)
    return parser


def _json(value) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False))


def _load_yaml(path: Path) -> dict:
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError(f"YAML phải là mapping: {path}")
    return config


def _paths(args, saved=None):
    if saved:
        dataset = args.dataset or list(map(Path, saved["dataset_paths"]))
        model = args.model or Path(saved["model_path"])
        cache = args.cache or Path(saved["cache_path"])
    else:
        dataset = args.dataset or discover_datasets(ROOT)
        model = args.model or discover_model(ROOT)
        cache = getattr(args, "cache", None) or OUTPUTS / "embeddings.sqlite3"
    return [path.resolve() for path in dataset], model.resolve(), cache.resolve()


def _implementation(method):
    module = METHODS[method][0]
    files = (HERE / "methods" / f"{module}.py", HERE / "methods/base.py",
             HERE / "replay.py", HERE / "hotness.py")
    signature = hashlib.sha256()
    for file in files:
        signature.update(file.read_text(encoding="utf-8").encode())
    return signature.hexdigest()


def _common(args):
    defaults = _load_yaml(HERE / "configs/common.yaml")
    custom = _load_yaml(args.common_config)
    if custom.keys() - defaults.keys():
        raise ValueError(f"Cấu hình chung có khóa lạ: {custom.keys() - defaults.keys()}")
    config = defaults | custom
    if args.init_size is not None:
        config["init_size"] = args.init_size
    for name in ("init_size", "checkpoint_interval"):
        if type(config[name]) is not int or config[name] < 1:
            raise ValueError(f"{name} phải là số nguyên dương")
    for name in ("inactivity_days", "half_life_hours"):
        if not config[name] > 0:
            raise ValueError(f"{name} phải dương")
    return config


def _params(args, method):
    path = getattr(args, "config", None) or HERE / "configs" / f"{method}_{METHODS[method][0]}.yaml"
    params = _load_yaml(path)["adapted_default"].copy()
    for change in getattr(args, "set", []):
        name, separator, value = change.partition("=")
        if not separator or name not in params:
            raise ValueError(f"Tham số phương pháp không hợp lệ: {change}")
        params[name] = yaml.safe_load(value)
    if not params["cycle_hours"] > 0:
        raise ValueError("cycle_hours phải dương")
    return params


def _execute(writer, run_id, name, articles, vectors, config, max_cycles):
    module, class_name = METHODS[name]
    implementation = importlib.import_module(f".methods.{module}", __package__)
    by_id = {item.article_id: item for item in articles}
    mapping = dict(zip(by_id, vectors, strict=True))
    method = getattr(implementation, class_name)(by_id, mapping, config["params"],
                                                 inactivity_days=config["common"]["inactivity_days"])
    run_replay(writer, run_id, method, articles, config, max_cycles)
    _json({"run_id": run_id, "method": name, "status": writer.run(run_id)["status"],
           "last_cycle": writer.last_cycle(run_id)})


def _experiment(args):
    if args.max_cycles is not None and args.max_cycles < 0:
        raise ValueError("--max-cycles phải không âm")
    saved = None
    if args.command == "resume":
        with Reader(args.db) as reader:
            record = reader.run(args.run_id)
        if record["status"] == "complete":
            _json({"run_id": args.run_id, "status": "complete"})
            return
        saved = json.loads(record["config_json"])
        if _implementation(record["method"]) != saved["implementation"]:
            raise ValueError("Mã thuật toán khác run đã lưu. Dùng phiên bản code gốc hoặc tạo run mới.")
    dataset, model, cache = _paths(args, saved)
    articles, report = load_articles(dataset)
    limit = saved["article_limit"] if saved else args.article_limit
    common = saved["common"] if saved else _common(args)
    if limit is not None:
        if limit < 1:
            raise ValueError("--article-limit phải dương")
        articles = articles[:limit]
    if len(articles) < common["init_size"]:
        raise ValueError(f"Chỉ có {len(articles):,} bài cho INIT {common['init_size']:,}; dùng --init-size phù hợp.")
    fingerprint = corpus_digest(articles)
    vectors, meta = build_embeddings(articles, model, cache, build=False)
    dependencies = {name: version(name) for name in ("numpy", "networkx")}
    if saved:
        if (fingerprint != record["dataset"] or meta["fingerprint"] != saved["embedding_fingerprint"]
                or dependencies != saved["dependencies"]):
            raise ValueError("Dataset, embedding cache hoặc thư viện khác run đã lưu.")
        with Writer(args.db) as writer:
            _execute(writer, args.run_id, record["method"], articles, vectors, saved, args.max_cycles)
        return

    names = [args.method] if args.command == "run" else ["p4", "p1", "p2", "p3"]
    with Writer(args.db) as writer:
        for name in names:
            run_id = getattr(args, "run_id", None) or f"{name}-{uuid4().hex[:12]}"
            config = dict(
                dataset_paths=list(map(str, dataset)), data_report=report, model_path=str(model),
                model=meta["model"], cache_path=str(cache), embedding_fingerprint=meta["fingerprint"],
                article_limit=limit, initial_max_cycles=args.max_cycles, common=common,
                params=_params(args, name),
                implementation=_implementation(name), dependencies=dependencies,
            )
            writer.create_run(run_id, name, fingerprint, config, articles)
            logging.info("Run %s (%s): %s", run_id, name, config["params"])
            _execute(writer, run_id, name, articles, vectors, config, args.max_cycles)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = _parser().parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        if args.command in {"inspect-data", "build-embeddings"}:
            dataset, model, cache = _paths(args)
            articles, report = load_articles(dataset)
            if args.command == "inspect-data":
                _json({"data": report, "model": inspect_model(model)})
            else:
                _, meta = build_embeddings(articles, model, cache, batch_size=args.batch_size,
                                           device=args.device, limit=args.limit)
                _json(meta)
        elif args.command in {"run", "run-all", "resume"}:
            _experiment(args)
        elif args.command == "export":
            with Reader(args.db) as reader:
                result = reader.export_csv(args.run_id, args.cycle, args.cluster_id)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("xb") as destination:
                destination.write(result)
            print(args.output)
        else:
            return subprocess.call([sys.executable, "-m", "streamlit", "run", str(HERE / "dashboard.py"),
                                    "--server.address", "127.0.0.1", "--server.port", str(args.port),
                                    "--browser.gatherUsageStats", "false",
                                    "--", "--db", str(args.db.resolve())], cwd=ROOT)
    except (ValueError, OSError, sqlite3.Error, yaml.YAMLError, KeyError) as error:
        logging.error("%s", error)
        return 1
    except KeyboardInterrupt:
        logging.info("Đã dừng. Dùng resume với run_id để tiếp tục từ checkpoint gần nhất.")
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

import { useState, type CSSProperties, type ReactNode } from "react";
import { sourceName } from "../lib/sources";

/** Ảnh nhỏ hơn mức này (icon, ảnh 1×1 lọt qua bộ lọc) bị phóng to sẽ nhoè → coi như ảnh lỗi. */
const MIN_NATURAL_WIDTH = 200;

/**
 * Ảnh của bài báo, hiển thị thẳng từ CDN của báo (hotlink, không lưu bytes ảnh).
 * - `referrerPolicy="no-referrer"`: CDN Dân Trí trả 403 khi Referer là domain lạ, 200 khi không có Referer.
 * - Khung tỉ lệ cố định (mặc định 16:9) có nền trung tính: ảnh tải chậm không làm nhảy bố cục. Ảnh lỗi (hoặc quá nhỏ):
 *   mặc định giữ khung nền trung tính, bỏ chú thích; `hideOnError` → không hiện gì (ảnh chính: đầu trang, thư viện).
 * - Trạng thái ghi ở `data-state` (KHÔNG dùng class: `.error`, `.ok` là class toàn cục của styles.css).
 * - alt = alt của báo, không có thì chú thích, không có nữa thì tiêu đề. `decorative`: ảnh trang trí cạnh một liên kết
 *   tiêu đề → alt rỗng + aria-hidden (trình đọc màn hình không đọc tiêu đề hai lần).
 */
export function ArticleImage({
  url, alt, caption, title, source, ratio = "16 / 9", className = "", showCaption = false, credit = false,
  eager = false, extra, hideOnError = false, decorative = false, onError,
}: {
  url: string;
  alt?: string | null;
  caption?: string | null;
  title?: string | null;
  source?: string | null;
  ratio?: string;
  className?: string;
  /** hiện chú thích dưới ảnh (tối đa 3 dòng, đủ chữ ở tooltip) */
  showCaption?: boolean;
  /** hiện dòng "Ảnh: <tên báo>" */
  credit?: boolean;
  /** ảnh nằm trong màn hình đầu: tải ngay, không lazy */
  eager?: boolean;
  /** nội dung thêm cuối dòng chú thích (vd. link bài gốc) */
  extra?: ReactNode;
  /** ảnh lỗi → không hiện gì (thay vì khung nền trung tính) */
  hideOnError?: boolean;
  /** ảnh trang trí: alt="" + aria-hidden */
  decorative?: boolean;
  onError?: () => void;
}) {
  const [state, setState] = useState<"loading" | "ok" | "error">("loading");
  const [shown, setShown] = useState(url);
  if (shown !== url) {                 // cùng khung, ảnh khác (vd. đổi giờ ở trang chủ): tải lại từ đầu
    setShown(url);
    setState("loading");
  }
  const fail = () => {
    setState("error");
    onError?.();
  };
  if (state === "error" && hideOnError) return null;
  const text = decorative ? "" : alt || caption || title || "";
  const ok = state !== "error";
  const hasCaption = ok && ((showCaption && !!caption) || (credit && !!source) || !!extra);
  return (
    <figure className={`aimg ${className}`} aria-hidden={decorative || undefined}>
      <div className="aimg-frame" data-state={state} style={{ aspectRatio: ratio } as CSSProperties}>
        {ok && (
          <img src={url} alt={text} referrerPolicy="no-referrer" loading={eager ? "eager" : "lazy"} decoding="async"
               onLoad={(e) => (e.currentTarget.naturalWidth < MIN_NATURAL_WIDTH ? fail() : setState("ok"))}
               onError={fail} />
        )}
      </div>
      {hasCaption && (
        <figcaption className="aimg-cap">
          {showCaption && caption && <span className="aimg-text" title={caption}>{caption}</span>}
          {credit && source && <span className="aimg-credit">Ảnh: {sourceName(source)}</span>}
          {extra}
        </figcaption>
      )}
    </figure>
  );
}

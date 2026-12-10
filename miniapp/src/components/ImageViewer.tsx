import { useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import styles from "./AuthenticatedImage.module.css";

type Size = { width: number; height: number };

export function ImageViewer({ src, alt, width, height, onClose }: {
  src: string;
  alt: string;
  width?: number;
  height?: number;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const [image, setImage] = useState<Size | null>(width && height ? { width, height } : null);
  const [frame, setFrame] = useState<Size | null>(null);
  const [scale, setScale] = useState(1);

  useLayoutEffect(() => {
    const element = dialog.current;
    const scroller = viewport.current;
    if (!element || !scroller) return;
    const previousFocus = document.activeElement;
    const previousOverflow = document.body.style.overflow;
    element.showModal();
    document.body.style.overflow = "hidden";
    closeButton.current?.focus({ preventScroll: true });

    const measure = () => {
      const { width, height } = scroller.getBoundingClientRect();
      if (width > 0 && height > 0) setFrame({ width, height });
    };
    const observer = new ResizeObserver(measure);
    observer.observe(scroller);
    measure();
    return () => {
      observer.disconnect();
      if (element.open) element.close();
      document.body.style.overflow = previousOverflow;
      if (previousFocus instanceof HTMLElement && previousFocus.isConnected) {
        previousFocus.focus({ preventScroll: true });
      }
    };
  }, []);

  const fit = image && frame ? Math.min(frame.width / image.width, frame.height / image.height) * scale : null;
  const display = image && fit !== null ? { width: image.width * fit, height: image.height * fit } : undefined;
  const canvas = display && frame ? {
    width: Math.max(frame.width, display.width), height: Math.max(frame.height, display.height),
  } : undefined;

  useLayoutEffect(() => {
    const scroller = viewport.current;
    if (scroller) scroller.scrollTo(
      (scroller.scrollWidth - scroller.clientWidth) / 2,
      (scroller.scrollHeight - scroller.clientHeight) / 2,
    );
  }, [scale, frame, image]);

  return createPortal(
    <dialog
      ref={dialog}
      className={styles.viewer}
      data-telegram-back
      aria-label={alt}
      onClose={(event) => { if (!event.currentTarget.open) onClose(); }}
      onClick={(event) => { if (event.target === event.currentTarget) event.currentTarget.close(); }}
    >
      <button ref={closeButton} className={styles.closeButton} type="button" aria-label="Закрыть изображение"
        onClick={() => dialog.current?.close()}>×</button>
      <div className={styles.fullImageViewport} ref={viewport}>
        <div className={styles.imageCanvas} style={canvas}>
          <img
            src={src}
            alt={alt}
            className={styles.fullImage}
            style={display}
            draggable={false}
            onLoad={(event) => {
              const { naturalWidth, naturalHeight } = event.currentTarget;
              if (naturalWidth && naturalHeight) setImage({ width: naturalWidth, height: naturalHeight });
            }}
          />
        </div>
      </div>
      <div className={styles.zoomControls}>
        <button type="button" disabled={scale <= 1} onClick={() => setScale(value => Math.max(1, value - .5))} aria-label="Уменьшить">−</button>
        <button type="button" onClick={() => setScale(1)} aria-label="Исходный масштаб">{Math.round(scale * 100)}%</button>
        <button type="button" disabled={scale >= 4} onClick={() => setScale(value => Math.min(4, value + .5))} aria-label="Увеличить">+</button>
      </div>
    </dialog>,
    document.body,
  );
}

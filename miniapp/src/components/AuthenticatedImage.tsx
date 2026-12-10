import { useEffect, useState } from "react";
import { fetchAuthorizedBlob } from "../lib/apiClient";
import { ImageViewer } from "./ImageViewer";
import styles from "./AuthenticatedImage.module.css";

interface AuthenticatedImageProps {
  src: string;
  alt: string;
  className?: string;
  width?: number;
  height?: number;
  hintBelow?: boolean;
}

/** Защищённые media-endpoint'ы требуют Bearer-токен, который обычный <img src> не отправляет. */
export function AuthenticatedImage(props: AuthenticatedImageProps) {
  return <AuthenticatedImageRequest key={props.src} {...props} />;
}

function AuthenticatedImageRequest({ src, alt, className, width, height, hintBelow }: AuthenticatedImageProps) {
  const [objectUrl, setObjectUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let active = true;
    let createdUrl: string | null = null;
    const controller = new AbortController();

    fetchAuthorizedBlob(src, controller.signal)
      .then((blob) => {
        if (!active) return;
        createdUrl = URL.createObjectURL(blob);
        setObjectUrl(createdUrl);
      })
      .catch(() => {
        if (active) setFailed(true);
      });

    return () => {
      active = false;
      controller.abort();
      if (createdUrl) URL.revokeObjectURL(createdUrl);
    };
  }, [src, retry]);

  if (failed) return <div className={styles.loadError} role="status">
    <p>Изображение не загрузилось</p>
    <button type="button" onClick={() => { setFailed(false); setObjectUrl(null); setRetry((value) => value + 1); }}>Повторить загрузку</button>
  </div>;
  if (!objectUrl) return (
    <div aria-hidden="true" className={className} style={width && height ? { aspectRatio: `${width} / ${height}` } : undefined}>
      Загрузка изображения…
    </div>
  );

  return (
    <>
      <button
        type="button"
        className={styles.zoomTrigger}
        onClick={() => setExpanded(true)}
        aria-label={`Открыть изображение «${alt}» в полном размере`}
      >
        <img src={objectUrl} alt={alt} className={className} width={width} height={height}
          onError={() => { setFailed(true); setExpanded(false); }} />
        <span className={hintBelow ? styles.zoomHintBelow : styles.zoomHint}>Нажмите, чтобы увеличить</span>
      </button>

      {expanded && <ImageViewer src={objectUrl} alt={alt} width={width} height={height} onClose={() => setExpanded(false)} />}
    </>
  );
}

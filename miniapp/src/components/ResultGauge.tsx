import { useId, useLayoutEffect, useRef } from "react";
import { animateResult } from "../lib/resultSweep";
import { resultImpact } from "../lib/telegram";
import styles from "./ResultGauge.module.css";

const arc = "M42 124a60 60 0 1 1 60 0";

export function ResultGauge({ percent, animate = true }: { percent: number; animate?: boolean }) {
  const gradient = useId();
  const fill = useRef<SVGPathElement>(null);
  const count = useRef<HTMLSpanElement>(null);
  const value = Number.isFinite(percent) ? Math.max(0, Math.min(100, Math.round(percent))) : 0;
  const play = animate && value > 0;

  useLayoutEffect(() => {
    if (play && fill.current && count.current) {
      return animateResult(fill.current, count.current, value, resultImpact);
    }
  }, [play, value]);

  return (
    <div className={styles.gauge} data-play={play} role="img" aria-label={`Верно ${value}%`}>
      <svg aria-hidden="true" viewBox="0 0 144 136" fill="none" strokeWidth="11" strokeLinecap="round">
        <defs>
          <linearGradient id={gradient} x1="0" y1="0" x2="1" y2="0.6">
            <stop stopColor="var(--gauge-light)" />
            <stop offset="1" stopColor="var(--gauge-color)" />
          </linearGradient>
        </defs>
        <path d={arc} stroke="currentColor" opacity=".14" />
        {value > 0 && (
          <path ref={fill} className={styles.fill} d={arc} pathLength="100" stroke={`url(#${gradient})`}
            strokeDasharray="100 100" strokeDashoffset={100 - value} />
        )}
      </svg>
      <div className={styles.label} aria-hidden="true">
        <strong><span ref={count}>{value}</span><span>%</span></strong>
        <small>верно</small>
      </div>
    </div>
  );
}

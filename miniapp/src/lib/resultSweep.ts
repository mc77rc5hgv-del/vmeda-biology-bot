const duration = 1500;
// Telegram exposes impact styles. Shorter gaps make the crescendo feel continuous.
const pulses = [100, 300, 480, 640, 780, 905, 1020, 1125, 1220, 1305, 1385, 1460];

export function animateResult(
  fill: SVGPathElement,
  count: HTMLSpanElement,
  target: number,
  impact?: (style: "soft" | "light" | "medium") => void,
) {
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let frame = 0;
  let next = 0;
  let lastPulse = -Infinity;

  // Update both elements from one clock without re-rendering the results page.
  function draw(amount: number) {
    fill.setAttribute("stroke-dashoffset", String(100 - amount));
    fill.style.visibility = amount === 0 ? "hidden" : "";
    const label = String(Math.floor(amount));
    if (count.textContent !== label) count.textContent = label;
  }

  function finish() {
    cancelAnimationFrame(frame);
    document.removeEventListener("visibilitychange", finish);
    reduced.removeEventListener?.("change", finish);
    draw(target);
  }

  const start = performance.now();
  function tick(now: number) {
    const elapsed = Math.max(0, now - start);
    if (elapsed >= duration || document.hidden || reduced.matches) return finish();
    const t = elapsed / duration;
    draw(target * t * t * (3 - 2 * t));

    // Drop missed pulses instead of firing a burst after a slow frame.
    if (next < pulses.length && elapsed >= pulses[next]) {
      while (next < pulses.length && elapsed >= pulses[next]) next++;
      if (elapsed - lastPulse >= 60) {
        impact?.(next <= 3 ? "soft" : next <= 10 ? "light" : "medium");
        lastPulse = elapsed;
      }
    }
    frame = requestAnimationFrame(tick);
  }

  if (reduced.matches || document.hidden) {
    draw(target);
    return;
  }
  draw(0);
  document.addEventListener("visibilitychange", finish);
  reduced.addEventListener?.("change", finish);
  frame = requestAnimationFrame(tick);
  return finish;
}

import { useEffect, useRef, useState } from 'react';

/** 背景光晕 + 鼠标跟随光斑（类 DeepSeek Harness 氛围彩蛋） */
export default function AmbientBackground() {
  const rootRef = useRef<HTMLDivElement>(null);
  const [burst, setBurst] = useState(false);
  const burstTimer = useRef<number | null>(null);

  useEffect(() => {
    const el = rootRef.current;
    if (!el) return;

    let raf = 0;
    let targetX = 0.5;
    let targetY = 0.35;
    let curX = 0.5;
    let curY = 0.35;

    const onMove = (e: PointerEvent) => {
      targetX = e.clientX / window.innerWidth;
      targetY = e.clientY / window.innerHeight;
    };

    const tick = () => {
      curX += (targetX - curX) * 0.06;
      curY += (targetY - curY) * 0.06;
      el.style.setProperty('--mx', `${(curX * 100).toFixed(2)}%`);
      el.style.setProperty('--my', `${(curY * 100).toFixed(2)}%`);
      raf = requestAnimationFrame(tick);
    };

    window.addEventListener('pointermove', onMove, { passive: true });
    raf = requestAnimationFrame(tick);

    return () => {
      window.removeEventListener('pointermove', onMove);
      cancelAnimationFrame(raf);
    };
  }, []);

  useEffect(() => {
    /** 彩蛋：连点品牌区 5 次触发短暂极光爆发 */
    let clicks = 0;
    let resetTimer = 0;

    const onBrandClick = (e: MouseEvent) => {
      const t = e.target as HTMLElement | null;
      if (!t?.closest('.nav__brand')) return;
      clicks += 1;
      window.clearTimeout(resetTimer);
      resetTimer = window.setTimeout(() => {
        clicks = 0;
      }, 900);
      if (clicks >= 5) {
        clicks = 0;
        setBurst(true);
        if (burstTimer.current) window.clearTimeout(burstTimer.current);
        burstTimer.current = window.setTimeout(() => setBurst(false), 4200);
      }
    };

    document.addEventListener('click', onBrandClick);
    return () => {
      document.removeEventListener('click', onBrandClick);
      window.clearTimeout(resetTimer);
      if (burstTimer.current) window.clearTimeout(burstTimer.current);
    };
  }, []);

  return (
    <div
      ref={rootRef}
      className={`ambient${burst ? ' ambient--burst' : ''}`}
      aria-hidden
    >
      <div className="ambient__base" />
      <div className="ambient__mesh" />
      <div className="ambient__orb ambient__orb--1" />
      <div className="ambient__orb ambient__orb--2" />
      <div className="ambient__orb ambient__orb--3" />
      <div className="ambient__orb ambient__orb--4" />
      <div className="ambient__cursor" />
      <div className="ambient__grain" />
      <div className="ambient__vignette" />
    </div>
  );
}

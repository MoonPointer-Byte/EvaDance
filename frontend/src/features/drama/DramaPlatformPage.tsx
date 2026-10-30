import { useEffect, useRef } from 'react';
import { useTheme } from '../../theme/ThemeContext';
import { Link } from 'react-router-dom';

function ThemeAwareDramaFrame({ src, title }: { src: string; title: string }) {
  const { theme } = useTheme();
  const frameRef = useRef<HTMLIFrameElement>(null);
  const initialSrc = useRef(`${src}${src.includes('?') ? '&' : '?'}theme=${encodeURIComponent(theme)}`);

  const sendTheme = () => {
    frameRef.current?.contentWindow?.postMessage(
      { type: 'eva-theme', theme },
      window.location.origin,
    );
  };

  useEffect(() => {
    sendTheme();
  }, [theme]);

  return (
    <iframe
      ref={frameRef}
      className="drama-platform-frame"
      title={title}
      src={initialSrc.current}
      onLoad={sendTheme}
    />
  );
}

export default function DramaPlatformPage() {
  return (
    <section className="drama-platform-shell">
      <header className="drama-platform-toolbar glass-surface">
        <div>
          <h1>短剧管理</h1>
        </div>
        <Link to="/drama/rules">规则库管理</Link>
      </header>
      <ThemeAwareDramaFrame
        title="短剧管理工作台"
        src="/api/drama/ui/app?embedded=1"
      />
    </section>
  );
}

export function DramaRulesPage() {
  return (
    <section className="drama-platform-shell drama-platform-shell--rules">
      <header className="drama-platform-toolbar glass-surface">
        <div><h1>短剧规则库</h1></div>
        <Link to="/drama">返回短剧工作台</Link>
      </header>
      <ThemeAwareDramaFrame
        title="短剧规则库管理"
        src="/api/drama/ui/rules-admin"
      />
    </section>
  );
}

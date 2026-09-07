import { Link } from 'react-router-dom';
import type { ReactNode } from 'react';
import './module-settings.css';

type Props = {
  areaLabel: string;
  title: string;
  description: string;
  backTo: string;
  backLabel: string;
  children: ReactNode;
  footer?: ReactNode;
  banner?: { type: 'ok' | 'err'; text: string } | null;
};

export default function ModuleSettingsLayout({
  areaLabel,
  title,
  description,
  backTo,
  backLabel,
  children,
  footer,
  banner,
}: Props) {
  return (
    <main className="ms-shell">
      <header className="ms-head">
        <div>
          <p className="ms-kicker">{areaLabel}</p>
          <h1>{title}</h1>
          <p className="ms-sub">{description}</p>
        </div>
        <Link className="ms-back" to={backTo}>
          ← {backLabel}
        </Link>
      </header>
      {banner?.text ? (
        <div className={`ms-banner ${banner.type === 'err' ? 'is-err' : 'is-ok'}`}>{banner.text}</div>
      ) : null}
      <section className="ms-card">{children}</section>
      {footer ? <div className="ms-footer">{footer}</div> : null}
    </main>
  );
}

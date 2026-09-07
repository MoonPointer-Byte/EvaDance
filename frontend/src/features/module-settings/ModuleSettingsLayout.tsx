import { Link } from 'react-router-dom';
import type { ReactNode } from 'react';
import './module-settings.css';

type Props = {
  /** 可选；空则不渲染顶部 kicker */
  areaLabel?: string;
  /** 可选；与 back 皆空时不渲染页头 */
  title?: string;
  /** 可选；空则不渲染副标题 */
  description?: string;
  backTo?: string;
  backLabel?: string;
  children: ReactNode;
  footer?: ReactNode;
  /** 把 footer 放进卡片内底部（默认在卡片外） */
  footerInCard?: boolean;
  banner?: { type: 'ok' | 'err'; text: string } | null;
  /** 铺满主内容区宽度（默认开启） */
  wide?: boolean;
  /** 加高卡片与内边距 */
  roomy?: boolean;
};

export default function ModuleSettingsLayout({
  areaLabel,
  title,
  description,
  backTo,
  backLabel,
  children,
  footer,
  footerInCard = false,
  banner,
  wide = true,
  roomy = false,
}: Props) {
  const showHead = Boolean(areaLabel || title || description || (backTo && backLabel));

  return (
    <main className={`ms-shell${wide ? ' ms-shell--wide' : ''}${roomy ? ' ms-shell--roomy' : ''}`}>
      {showHead ? (
        <header className="ms-head">
          <div>
            {areaLabel ? <p className="ms-kicker">{areaLabel}</p> : null}
            {title ? <h1>{title}</h1> : null}
            {description ? <p className="ms-sub">{description}</p> : null}
          </div>
          {backTo && backLabel ? (
            <Link className="ms-back" to={backTo}>
              ← {backLabel}
            </Link>
          ) : null}
        </header>
      ) : null}
      {banner?.text ? (
        <div className={`ms-banner ${banner.type === 'err' ? 'is-err' : 'is-ok'}`}>{banner.text}</div>
      ) : null}
      <section className={`ms-card${roomy ? ' ms-card--roomy' : ''}`}>
        {children}
        {footer && footerInCard ? <div className="ms-card-actions">{footer}</div> : null}
      </section>
      {footer && !footerInCard ? <div className="ms-footer">{footer}</div> : null}
    </main>
  );
}

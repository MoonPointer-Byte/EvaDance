import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import type { ModuleItem } from '../api/client';
import ModuleCard from '../components/ModuleCard';
import { useCatalogModules } from '../hooks/useCatalogModules';
import './intro.css';

const PILLARS = [
  {
    code: 'modules',
    title: '能力即模块',
    en: 'Capabilities as modules',
    desc: '数据分析、自动推送、分配与抓取各自独立；配置页与操作页分开，即插即用。',
  },
  {
    code: 'trace',
    title: '每次执行可追溯',
    en: 'Every run is traceable',
    desc: '同步、推送、分配结果按模块与日期落盘，资源中心可回看下载。',
  },
  {
    code: 'schedule',
    title: '定时与手动并存',
    en: 'Scheduled and on-demand',
    desc: 'Cron 调度数据分析同步与推送流水线；也支持页面上手动试跑与立即执行。',
  },
];

const SURFACES = [
  {
    id: 'tools',
    label: 'Tools',
    title: '工具面',
    desc: 'BI / 飞书抓取、CSV 预览、数据分析同步到 MySQL，并做查询与分析。',
    to: '/tools',
    lines: [
      '$ evadance tools data-analysis --sync',
      '→ satori dash → bi_satori_dash_*',
      '→ query · analyze · archive',
    ],
  },
  {
    id: 'automation',
    label: 'Automation',
    title: '自动化面',
    desc: '优化师分配、端原生预览、自动推送与定时任务调度，规则可配置。',
    to: '/automation',
    lines: [
      '$ evadance automation auto-push',
      '→ cron · preview · feishu IM',
      '→ scheduler pipelines',
    ],
  },
  {
    id: 'agent',
    label: 'Agent',
    title: 'Agent 面',
    desc: '对话编排工具调用：抓取、分析、推送与分配，写操作需确认。',
    to: '/agent',
    lines: [
      '$ evadance agent ask',
      '→ plan tools · confirm writes',
      '→ data_analysis / auto_push / …',
    ],
  },
  {
    id: 'resources',
    label: 'Archive',
    title: '资源面',
    desc: '各模块执行产物集中存放，按工具 / 自动化与日期浏览下载。',
    to: '/resources',
    lines: [
      '$ evadance resources ls',
      '→ tools/data-analysis/…',
      '→ automation/auto-push/…',
    ],
  },
];

export default function IntroPage() {
  const { modules } = useCatalogModules();
  const [ready, setReady] = useState(false);
  const [surfaceId, setSurfaceId] = useState(SURFACES[0].id);
  const [copied, setCopied] = useState<string | null>(null);

  useEffect(() => {
    const id = requestAnimationFrame(() => setReady(true));
    return () => cancelAnimationFrame(id);
  }, []);

  const surface = useMemo(
    () => SURFACES.find((s) => s.id === surfaceId) ?? SURFACES[0],
    [surfaceId],
  );
  const featured = useMemo(() => {
    const order = ['tools', 'automation', 'agent', 'resources'];
    return [...modules].sort((a, b) => {
      const ai = order.indexOf(a.category);
      const bi = order.indexOf(b.category);
      const av = ai < 0 ? 99 : ai;
      const bv = bi < 0 ? 99 : bi;
      if (av !== bv) return av - bv;
      return a.name.localeCompare(b.name, 'zh-CN');
    });
  }, [modules]);

  async function copyText(text: string, key: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(key);
      window.setTimeout(() => setCopied(null), 1600);
    } catch {
      /* ignore */
    }
  }

  return (
    <div className={`intro${ready ? ' is-ready' : ''}`}>
      <section className="intro-hero">
        <div className="intro-hero__grid">
          <div className="intro-hero__copy">
            <h1 className="intro-hero__statement">
              <span className="intro-hero__brand">EvaDance</span>
              <span className="intro-hero__line">Everything in one flow</span>
            </h1>
            <p className="intro-hero__lede">
              抓取、分析、推送与分配在同一平台编排。模块配置独立维护，源码级能力持续接入。
            </p>
            <div className="intro-hero__actions">
              <Link className="intro-btn intro-btn--primary" to="/tools">
                进入工具
              </Link>
              <Link className="intro-btn intro-btn--ghost" to="/automation">
                打开自动化
              </Link>
            </div>
            <div className="intro-cmds">
              <button
                type="button"
                className="intro-cmd"
                onClick={() => copyText('cd EvaDance && ./start.sh', 'start')}
              >
                <span className="intro-cmd__prompt">$</span>
                <code>cd EvaDance && ./start.sh</code>
                <span className="intro-cmd__copy">{copied === 'start' ? '已复制' : '复制'}</span>
              </button>
              <button
                type="button"
                className="intro-cmd"
                onClick={() => copyText('open http://localhost:5173', 'open')}
              >
                <span className="intro-cmd__prompt">$</span>
                <code>open http://localhost:5173</code>
                <span className="intro-cmd__copy">{copied === 'open' ? '已复制' : '复制'}</span>
              </button>
            </div>
          </div>

          <div className="intro-hero__panel">
            <div className="intro-console intro-console--hero" aria-hidden>
              <div className="intro-console__bar">
                <span />
                <span />
                <span />
                <em>evadance · {surface.label.toLowerCase()}</em>
              </div>
              <pre className="intro-console__pre">
                {surface.lines.map((line) => (
                  <code key={line}>{line}</code>
                ))}
                <code className="intro-console__cursor">▌</code>
              </pre>
            </div>
            <div className="intro-hero__modes">
              {SURFACES.map((s) => (
                <button
                  key={s.id}
                  type="button"
                  className={`intro-mode${s.id === surfaceId ? ' is-active' : ''}`}
                  onClick={() => setSurfaceId(s.id)}
                >
                  <strong>{s.label}</strong>
                  <span>{s.title}</span>
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="intro-hero__pillars">
          {PILLARS.map((p, i) => (
            <article key={p.code} className="intro-pillar intro-pillar--compact" style={{ ['--i' as string]: i }}>
              <span className="intro-pillar__idx">0{i + 1}</span>
              <h3 className="intro-pillar__title">{p.title}</h3>
              <p className="intro-pillar__desc">{p.desc}</p>
            </article>
          ))}
        </div>
      </section>

      <section className="intro-block">
        <div className="intro-block__head intro-block__head--center">
          <p className="intro-kicker">Surfaces</p>
          <h2 className="intro-mega">Four surfaces. One platform.</h2>
        </div>

        <div className="intro-surface">
          <div className="intro-surface__tabs" role="tablist">
            {SURFACES.map((s) => (
              <button
                key={s.id}
                type="button"
                role="tab"
                aria-selected={s.id === surfaceId}
                className={`intro-surface__tab${s.id === surfaceId ? ' is-active' : ''}`}
                onClick={() => setSurfaceId(s.id)}
              >
                {s.label}
              </button>
            ))}
          </div>

          <div className="intro-surface__body">
            <div className="intro-surface__copy">
              <h3>{surface.title}</h3>
              <p>{surface.desc}</p>
              <Link className="intro-btn intro-btn--primary" to={surface.to}>
                进入 {surface.label}
              </Link>
            </div>
            <div className="intro-console" aria-hidden>
              <div className="intro-console__bar">
                <span />
                <span />
                <span />
                <em>evadance · {surface.label.toLowerCase()}</em>
              </div>
              <pre className="intro-console__pre">
                {surface.lines.map((line) => (
                  <code key={line}>{line}</code>
                ))}
                <code className="intro-console__cursor">▌</code>
              </pre>
            </div>
          </div>
        </div>
      </section>

      <section className="intro-block intro-block--entries">
        <div className="intro-entries__head">
          <div>
            <p className="intro-kicker">Quick entries</p>
            <h2 className="intro-section-title">从模块直接开始</h2>
          </div>
          <p className="intro-entries__hint">
            共 {featured.length} 个模块 · 图标按 工具 / 自动化 / Agent / 资源 分类 · 悬停可改显示名
          </p>
        </div>
        <div className="card-grid">
          {featured.map((m) => (
            <ModuleCard key={m.code} item={m} />
          ))}
        </div>
      </section>
    </div>
  );
}

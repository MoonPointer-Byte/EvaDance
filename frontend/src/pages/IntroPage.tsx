import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, type ModuleItem } from '../api/client';
import ModuleCard from '../components/ModuleCard';
import './intro.css';

const PILLARS = [
  {
    code: 'modules',
    title: '能力即模块',
    en: 'Capabilities as modules',
    desc: 'BI 抓取、飞书同步、分配引擎各自独立，又能在同一平台组合使用。',
  },
  {
    code: 'trace',
    title: '每次执行可追溯',
    en: 'Every run is traceable',
    desc: '产出文件按工具与日期归档，分配会话留痕可回看，方便复盘。',
  },
  {
    code: 'open',
    title: '前期全面开放',
    en: 'Open by default',
    desc: '暂不校验权限，先把流程跑通；用户与角色体系后续接入。',
  },
];

const SURFACES = [
  {
    id: 'tools',
    label: 'Tools',
    title: '工具面',
    desc: '手动拉取 BI / 飞书数据，配置常用地址与产品线，结果落盘可预览。',
    to: '/tools',
    lines: [
      '$ evadance tools bi --today',
      '→ inspect dashboard · widget[0]',
      '→ write satori_bi_2026-09-02.csv',
    ],
  },
  {
    id: 'automation',
    label: 'Automation',
    title: '自动化面',
    desc: '优化师分配按权重跑通筛选、分析、回填；映射与规则可配置。',
    to: '/automation',
    lines: [
      '$ evadance automation assign',
      '→ filter feishu dramas',
      '→ weight by BI · write back',
    ],
  },
  {
    id: 'agent',
    label: 'Agent',
    title: 'Agent 面',
    desc: '规划中的智能辅助层，用于分析建议与流程编排实验。',
    to: '/agent',
    lines: [
      '$ evadance agent plan',
      '→ draft assignment hints',
      '→ (preview · coming soon)',
    ],
  },
  {
    id: 'resources',
    label: 'Archive',
    title: '资源面',
    desc: '自动化与工具的执行产物集中存放，按模块与日期浏览下载。',
    to: '/resources',
    lines: [
      '$ evadance resources ls',
      '→ automation/assignment/…',
      '→ tools/bi/2026-09-02/…',
    ],
  },
];

export default function IntroPage() {
  const [modules, setModules] = useState<ModuleItem[]>([]);
  const [ready, setReady] = useState(false);
  const [surfaceId, setSurfaceId] = useState(SURFACES[0].id);
  const [copied, setCopied] = useState<string | null>(null);

  useEffect(() => {
    api.catalog.modules().then((res) => setModules(res.items)).catch(() => setModules([]));
    const id = requestAnimationFrame(() => setReady(true));
    return () => cancelAnimationFrame(id);
  }, []);

  const surface = useMemo(
    () => SURFACES.find((s) => s.id === surfaceId) ?? SURFACES[0],
    [surfaceId]
  );
  const featured = useMemo(() => modules.slice(0, 6), [modules]);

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
      {/* Hero — statement first, DSH style */}
      <section className="intro-hero">
        <p className="intro-hero__eyebrow">
          <span className="intro-hero__dot" />
          EvaDance developer preview
        </p>
        <h1 className="intro-hero__statement">
          <span className="intro-hero__brand">EvaDance</span>
          <span className="intro-hero__line">Everything in one flow</span>
        </h1>
        <p className="intro-hero__lede">
          抓取、分配、归档在同一平台编排。前期开放使用，源码级能力持续接入。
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
      </section>

      {/* Philosophy */}
      <section className="intro-block">
        <div className="intro-block__head">
          <p className="intro-kicker">Design approach</p>
          <h2 className="intro-mega">
            Platform keeps work
            <br />
            moving in real contexts
          </h2>
          <p className="intro-block__lede">
            模型与脚本是能力，平台是 harness：让抓取与分配在真实业务环境里持续运转。
          </p>
        </div>
        <div className="intro-pillars">
          {PILLARS.map((p, i) => (
            <article key={p.code} className="intro-pillar" style={{ ['--i' as string]: i }}>
              <span className="intro-pillar__idx">0{i + 1}</span>
              <h3 className="intro-pillar__title">{p.title}</h3>
              <p className="intro-pillar__en">{p.en}</p>
              <p className="intro-pillar__desc">{p.desc}</p>
            </article>
          ))}
        </div>
      </section>

      {/* Surfaces / modes — like DSH Standard/Code/Minimal/Creator */}
      <section className="intro-block">
        <div className="intro-block__head">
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

          <div className="intro-modes">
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
      </section>

      {/* Entries */}
      <section className="intro-block intro-block--entries">
        <div className="intro-entries__head">
          <div>
            <p className="intro-kicker">Quick entries</p>
            <h2 className="intro-section-title">从模块直接开始</h2>
          </div>
          <p className="intro-entries__hint">悬停卡片可编辑显示名称</p>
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

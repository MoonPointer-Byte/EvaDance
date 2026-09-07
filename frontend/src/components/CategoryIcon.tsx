/** 四类入口图标：工具扳手 / 自动化机械臂 / Agent / 资源 — 单色描边 */

type Props = {
  category: string;
  size?: number;
};

export default function CategoryIcon({ category, size = 20 }: Props) {
  const common = {
    width: size,
    height: size,
    viewBox: '0 0 24 24',
    fill: 'none',
    stroke: 'currentColor',
    strokeWidth: 1.75,
    strokeLinecap: 'round' as const,
    strokeLinejoin: 'round' as const,
    'aria-hidden': true as const,
  };

  if (category === 'automation') {
    return (
      <svg {...common}>
        <circle cx="6" cy="18" r="2.25" />
        <path d="M8 17.2 12.2 9.5l3.3 2.4" />
        <path d="M12.2 9.5 15 4.8" />
        <circle cx="15.2" cy="4.2" r="1.6" />
        <path d="M15.5 11.9h4.2" />
        <path d="M19.7 11.9v3.2" />
      </svg>
    );
  }

  if (category === 'agent') {
    return (
      <svg {...common}>
        <rect x="5" y="8" width="14" height="11" rx="3" />
        <path d="M12 8V5" />
        <circle cx="12" cy="4" r="1.2" fill="currentColor" stroke="none" />
        <circle cx="9.2" cy="13" r="1.1" fill="currentColor" stroke="none" />
        <circle cx="14.8" cy="13" r="1.1" fill="currentColor" stroke="none" />
        <path d="M9.5 16.2h5" />
      </svg>
    );
  }

  if (category === 'resources') {
    return (
      <svg {...common}>
        <path d="M4 8.5 12 4l8 4.5v7L12 20l-8-4.5v-7Z" />
        <path d="M4 8.5 12 13l8-4.5" />
        <path d="M12 13v7" />
      </svg>
    );
  }

  return (
    <svg {...common}>
      <path d="M14.7 6.3a4.2 4.2 0 0 0-5.9 5.9L4 17l3 3 4.8-4.8a4.2 4.2 0 0 0 5.9-5.9l-2.5 2.5-2.2-.3-.3-2.2 2-2Z" />
    </svg>
  );
}

import { Link } from 'react-router-dom';
import './module-settings.css';

/** 使用页标题旁 → 独立配置页入口（文字链，勿放进状态 pill 区） */
export default function SettingsNavLink({ to, label = '模块配置' }: { to: string; label?: string }) {
  return (
    <Link className="ap-settings-link" to={to}>
      {label}
    </Link>
  );
}

import { useEffect, useState } from 'react';
import './schedule-picker.css';

export type ScheduleFreq = 'daily' | 'weekdays' | 'monday' | 'mwf' | 'custom';

const FREQ_OPTIONS: { value: ScheduleFreq; label: string }[] = [
  { value: 'daily', label: '每天' },
  { value: 'weekdays', label: '工作日（周一至周五）' },
  { value: 'monday', label: '每周一' },
  { value: 'mwf', label: '每周一三五' },
  { value: 'custom', label: '自定义表达式' },
];

function pad2(n: number) {
  return String(n).padStart(2, '0');
}

function parseTimeFromCron(cron: string): string {
  const parts = cron.trim().split(/\s+/);
  if (parts.length !== 5) return '08:00';
  const minute = Number(parts[0]);
  const hour = Number(parts[1]);
  if (
    Number.isNaN(minute) ||
    Number.isNaN(hour) ||
    minute < 0 ||
    minute > 59 ||
    hour < 0 ||
    hour > 23
  ) {
    return '08:00';
  }
  return `${pad2(hour)}:${pad2(minute)}`;
}

function detectFreq(cron: string): ScheduleFreq {
  const parts = cron.trim().split(/\s+/);
  if (parts.length !== 5) return 'custom';
  const [, , day, month, dow] = parts;
  if (day !== '*' || month !== '*') return 'custom';
  const d = dow.toLowerCase();
  if (d === '*') return 'daily';
  if (d === '1-5' || d === 'mon-fri') return 'weekdays';
  if (d === '1' || d === 'mon') return 'monday';
  if (d === '1,3,5' || d === 'mon,wed,fri') return 'mwf';
  return 'custom';
}

export function buildCron(freq: ScheduleFreq, time: string, customCron?: string): string {
  if (freq === 'custom') {
    return (customCron || '0 8 * * *').trim();
  }
  const m = /^(\d{1,2}):(\d{2})$/.exec(time.trim());
  const hour = m ? Math.min(23, Math.max(0, Number(m[1]))) : 8;
  const minute = m ? Math.min(59, Math.max(0, Number(m[2]))) : 0;
  const hm = `${minute} ${hour}`;
  if (freq === 'weekdays') return `${hm} * * mon-fri`;
  if (freq === 'monday') return `${hm} * * mon`;
  if (freq === 'mwf') return `${hm} * * mon,wed,fri`;
  return `${hm} * * *`;
}

export function describeCron(cron: string): string {
  const freq = detectFreq(cron);
  const time = parseTimeFromCron(cron);
  if (freq === 'daily') return `每天 ${time}`;
  if (freq === 'weekdays') return `工作日 ${time}`;
  if (freq === 'monday') return `每周一 ${time}`;
  if (freq === 'mwf') return `每周一三五 ${time}`;
  return `自定义 · ${cron.trim() || '—'}`;
}

type Props = {
  value: string;
  onChange: (cron: string) => void;
  disabled?: boolean;
  id?: string;
};

export default function SchedulePicker({ value, onChange, disabled, id }: Props) {
  const initialFreq = detectFreq(value || '0 8 * * *');
  const [freq, setFreq] = useState<ScheduleFreq>(initialFreq);
  const [time, setTime] = useState(parseTimeFromCron(value || '0 8 * * *'));
  const [custom, setCustom] = useState(value || '0 8 * * *');
  const [advanced, setAdvanced] = useState(initialFreq === 'custom');

  // Sync local UI when parent value changes externally (e.g. after refresh)
  useEffect(() => {
    const nextFreq = detectFreq(value || '0 8 * * *');
    setFreq(nextFreq);
    setTime(parseTimeFromCron(value || '0 8 * * *'));
    setCustom(value || '0 8 * * *');
    if (nextFreq === 'custom') setAdvanced(true);
  }, [value]);

  function emit(nextFreq: ScheduleFreq, nextTime: string, nextCustom: string) {
    onChange(buildCron(nextFreq, nextTime, nextCustom));
  }

  const label = describeCron(value || buildCron(freq, time, custom));

  return (
    <div className={`sp${disabled ? ' is-disabled' : ''}`} id={id}>
      <div className="sp-row">
        <label className="sp-field">
          <span>频率</span>
          <select
            value={freq}
            disabled={disabled}
            onChange={(e) => {
              const next = e.target.value as ScheduleFreq;
              setFreq(next);
              if (next === 'custom') setAdvanced(true);
              emit(next, time, custom);
            }}
          >
            {FREQ_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
        {freq !== 'custom' && (
          <label className="sp-field sp-field--time">
            <span>时间</span>
            <input
              type="time"
              value={time}
              disabled={disabled}
              onChange={(e) => {
                const next = e.target.value || '08:00';
                setTime(next);
                emit(freq, next, custom);
              }}
            />
          </label>
        )}
      </div>

      <p className="sp-summary">
        将在 <strong>{label}</strong> 自动执行（时区 Asia/Shanghai）
      </p>

      <button
        type="button"
        className="sp-advanced-toggle"
        disabled={disabled}
        onClick={() => setAdvanced((v) => !v)}
      >
        {advanced ? '收起表达式' : '高级：查看 / 编辑表达式'}
      </button>

      {advanced && (
        <label className="sp-field">
          <span>Cron 表达式（分 时 日 月 周）</span>
          <input
            value={freq === 'custom' ? custom : value}
            disabled={disabled}
            placeholder="0 8 * * *"
            onChange={(e) => {
              const next = e.target.value;
              setCustom(next);
              setFreq('custom');
              onChange(next);
            }}
          />
        </label>
      )}
    </div>
  );
}

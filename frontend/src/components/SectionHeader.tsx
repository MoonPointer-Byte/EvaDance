interface SectionHeaderProps {
  title: string;
  description?: string;
  searchValue?: string;
  onSearchChange?: (value: string) => void;
  searchPlaceholder?: string;
  showSearch?: boolean;
}

export default function SectionHeader({
  title,
  searchValue = '',
  onSearchChange,
  searchPlaceholder = '搜索功能、模块…',
  showSearch = true,
}: SectionHeaderProps) {
  return (
    <div className="section-header">
      <div className="section-header__row">
        <div className="section-header__text">
          <h2 className="section-header__title">{title}</h2>
        </div>
        {showSearch && (
          <div className="section-search">
            <span className="section-search__icon" aria-hidden>
              ⌕
            </span>
            <input
              type="search"
              className="section-search__input"
              value={searchValue}
              onChange={(e) => onSearchChange?.(e.target.value)}
              placeholder={searchPlaceholder}
              aria-label="搜索"
            />
          </div>
        )}
      </div>
    </div>
  );
}

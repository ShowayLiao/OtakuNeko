'use client';

import { Segmented, Icon } from '@lobehub/ui';
import { Button, Dropdown, Popover, theme, type MenuProps } from 'antd';
import {
  ArrowUpDown,
  Book,
  Bookmark,
  CheckSquare,
  ChevronDown,
  Clapperboard,
  Film,
  Gamepad2,
  LayoutGrid,
  Plus,
  SlidersHorizontal,
  Tv,
} from 'lucide-react';
import { useMemo } from 'react';

import { Header } from '@/components/header/Header';
import SearchBar from '@/components/header/SearchBar';
import type { MediaDensity, MediaViewMode } from '@/components/media/MediaPosterGrid';
import type { LibraryStatus } from '@/services/v2/types';

export interface CollectionHeaderProps {
  onSearch?: (value: string) => void;

  filterValue: string;
  onFilterChange: (value: string) => void;

  statusValue?: string;
  onStatusChange?: (value: string) => void;

  sortValue?: string;
  onSortChange?: (value: string) => void;

  density?: MediaDensity;
  onDensityChange?: (value: MediaDensity) => void;
  viewMode?: MediaViewMode;
  onViewModeChange?: (value: MediaViewMode) => void;

  totalCount?: number;
  searchResetKey?: number;
  onAddWork?: () => void;

  selectionMode?: boolean;
  onToggleSelectionMode?: () => void;
}

/** Type filter values are the ones the collections page already understands. */
const TYPE_OPTIONS = [
  { value: 'all', label: '全部', icon: <Icon icon={LayoutGrid} />, mobileIcon: LayoutGrid },
  { value: 'anime', label: '动画', icon: <Icon icon={Clapperboard} />, mobileIcon: Clapperboard },
  { value: 'tv', label: '剧集', icon: <Icon icon={Tv} />, mobileIcon: Tv },
  { value: 'movies', label: '电影', icon: <Icon icon={Film} />, mobileIcon: Film },
  { value: 'books', label: '书籍', icon: <Icon icon={Book} />, mobileIcon: Book },
  { value: 'games', label: '游戏', icon: <Icon icon={Gamepad2} />, mobileIcon: Gamepad2 },
];

type StatusFilterOption = { value: string; status: LibraryStatus | null; label: string };

function statusFiltersFor(filterValue: string): StatusFilterOption[] {
  let planned = '计划中';
  let inProgress = '进行中';
  let completed = '已完成';
  if (filterValue === 'anime' || filterValue === 'tv' || filterValue === 'movies') {
    planned = '想看';
    inProgress = '在看';
    completed = '已看';
  } else if (filterValue === 'books') {
    planned = '想读';
    inProgress = '在读';
    completed = '读过';
  } else if (filterValue === 'games') {
    planned = '想玩';
    inProgress = '在玩';
    completed = '玩过';
  }
  return [
    { value: 'all', status: null, label: '全部' },
    { value: 'watching', status: 'in_progress', label: inProgress },
    { value: 'planned', status: 'planned', label: planned },
    { value: 'on_hold', status: 'on_hold', label: '搁置' },
    { value: 'completed', status: 'completed', label: completed },
    { value: 'dropped', status: 'dropped', label: '放弃' },
  ];
}

const SORT_OPTIONS = [
  { value: 'updated_at', label: '最近更新' },
  { value: 'created_at', label: '收藏时间' },
  { value: 'rating', label: '我的评分' },
];

const DENSITY_OPTIONS: Array<{ value: MediaDensity; label: string }> = [
  { value: 'compact', label: '紧凑' },
  { value: 'standard', label: '标准' },
  { value: 'large', label: '大海报' },
];

/**
 * Collections header. Built on the shared `<Header>` so the page keeps the same
 * left/center/right rhythm as the rest of the app; only the controls inside the
 * center slot are collection specific.
 */
export default function CollectionHeader({
  onSearch,
  filterValue,
  onFilterChange,
  statusValue = 'all',
  onStatusChange,
  sortValue = 'updated_at',
  onSortChange,
  density = 'standard',
  onDensityChange,
  viewMode = 'poster',
  onViewModeChange,
  totalCount,
  searchResetKey = 0,
  onAddWork,
  selectionMode = false,
  onToggleSelectionMode,
}: CollectionHeaderProps) {
  const { token } = theme.useToken();

  const statusFilters = useMemo(() => statusFiltersFor(filterValue), [filterValue]);

  const statusSegmented = useMemo(
    () => statusFilters.map((option) => ({ value: option.value, label: option.label })),
    [statusFilters],
  );

  const statusMenu: MenuProps['items'] = statusFilters.map((option) => ({
    key: option.value,
    label: option.label,
  }));

  const sortLabel = SORT_OPTIONS.find((option) => option.value === sortValue)?.label ?? '最近更新';
  const sortMenu: MenuProps['items'] = SORT_OPTIONS.map((option) => ({
    key: option.value,
    label: option.label,
  }));

  const viewPanel = (
    <div className="ch-view-panel">
      <div className="ch-view-panel__label">浏览模式</div>
      <Segmented
        block
        size="small"
        value={viewMode}
        onChange={(value) => onViewModeChange?.(value as MediaViewMode)}
        options={[
          { value: 'poster', label: '海报' },
          { value: 'list', label: '列表' },
        ]}
      />
      <div className="ch-view-panel__label">海报密度</div>
      <Segmented
        block
        size="small"
        value={density}
        onChange={(value) => onDensityChange?.(value as MediaDensity)}
        options={DENSITY_OPTIONS.map((option) => ({ value: option.value, label: option.label }))}
      />
      <div className="ch-view-panel__hint">
        {DENSITY_OPTIONS.find((option) => option.value === density)?.label} ·{' '}
        {viewMode === 'poster' ? '海报墙' : '列表'}
      </div>
      {onToggleSelectionMode ? (
        <Button
          size="small"
          block
          icon={<CheckSquare size={14} />}
          onClick={() => {
            onToggleSelectionMode();
          }}
        >
          {selectionMode ? '退出批量选择' : '批量选择'}
        </Button>
      ) : null}
    </div>
  );

  return (
    <div className="w-full">
      <Header
        leftArea={
          <div
            className="ch-title"
            title={totalCount === undefined ? '我的收藏' : `我的收藏 · 共 ${totalCount} 部作品`}
          >
            <Bookmark size={20} style={{ color: token.colorPrimaryText }} />
            <span style={{ color: token.colorPrimaryText }}>我的收藏</span>
          </div>
        }
        centerArea={
          <div className="ch-center">
            <div className="ch-type-desktop">
              <Segmented
                value={filterValue}
                onChange={(value) => onFilterChange(value as string)}
                options={TYPE_OPTIONS.map(({ value, label, icon }) => ({ value, label, icon }))}
              />
            </div>

            <div className="ch-type-mobile" role="group" aria-label="作品类型筛选">
              {TYPE_OPTIONS.map(({ value, label, mobileIcon: MobileIcon }) => {
                const active = filterValue === value;
                return (
                  <button
                    key={value}
                    type="button"
                    aria-pressed={active}
                    className={`ch-type-mobile__item${active ? ' ch-type-mobile__item--active' : ''}`}
                    onClick={() => onFilterChange(value)}
                  >
                    <MobileIcon size={15} aria-hidden="true" />
                    <span>{label}</span>
                  </button>
                );
              })}
            </div>

            <div className="ch-actions-row">
              <div className="ch-status">
                <Segmented
                  value={statusValue}
                  onChange={(value) => onStatusChange?.(value as string)}
                  options={statusSegmented}
                />
              </div>

              {onStatusChange ? (
                <Dropdown
                  trigger={['click']}
                  menu={{
                    items: statusMenu,
                    selectable: true,
                    selectedKeys: [statusValue],
                    onClick: ({ key }) => onStatusChange(key),
                  }}
                >
                  <Button
                    className={`ch-status-compact${
                      statusValue !== 'all' ? ' ch-status-compact--active' : ''
                    }`}
                    size="small"
                    aria-label="筛选收藏状态"
                    iconPlacement="end"
                    icon={<ChevronDown size={13} />}
                  >
                    {statusFilters.find((option) => option.value === statusValue)?.label ?? '全部'}
                  </Button>
                </Dropdown>
              ) : null}

              <div className="ch-spacer" />

              <div className="ch-search">
                <SearchBar
                  key={searchResetKey}
                  onSearch={(value) => onSearch?.(value)}
                  debounceDelay={400}
                  placeholder="搜索收藏…"
                  shortKey="k"
                  allowClear
                  style={{ width: '100%' }}
                />
              </div>

              <Dropdown
                trigger={['click']}
                menu={{
                  items: sortMenu,
                  selectable: true,
                  selectedKeys: [sortValue],
                  onClick: ({ key }) => onSortChange?.(key),
                }}
              >
                <button
                  type="button"
                  className="ch-icon-button"
                  title={`排序方式：${sortLabel}`}
                  aria-label={`排序方式：${sortLabel}`}
                >
                  <ArrowUpDown aria-hidden size={18} />
                </button>
              </Dropdown>

              <Popover trigger="click" placement="bottomRight" content={viewPanel} arrow={false}>
                <button type="button" className="ch-icon-button" title="视图设置" aria-label="视图设置">
                  <SlidersHorizontal aria-hidden size={18} />
                </button>
              </Popover>

              {onToggleSelectionMode ? (
                <button
                  type="button"
                  className="ch-icon-button ch-batch-desktop"
                  onClick={onToggleSelectionMode}
                  title={selectionMode ? '退出批量选择' : '批量选择'}
                  aria-label={selectionMode ? '退出批量选择' : '批量选择'}
                  aria-pressed={selectionMode}
                >
                  <CheckSquare aria-hidden size={18} />
                </button>
              ) : null}

              {onAddWork ? (
                <Button className="ch-add" icon={<Plus size={16} />} onClick={onAddWork}>
                  <span className="ch-add__label">添加作品</span>
                </Button>
              ) : null}
            </div>
          </div>
        }
      />
    </div>
  );
}

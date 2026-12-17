import React from 'react';
import { ActionIcon, Tooltip } from '@lobehub/ui';
import { X } from 'lucide-react';
import { useAppTheme } from '@/components/providers/LobeProvider';
import Image from 'next/image';
import {
  EMPTY_IMAGE,
  mediaCardCategoryIcon,
  mediaCardCover,
  mediaCardThemeClass,
  mediaCardTitle,
} from '@/components/media/mediaCardView';
import type { MediaCardData } from '../collection/MediaCard';

//TODO: 将这里的日程按照schedule类型重置 

interface TimelineMediaCardProps {
  data: MediaCardData;
  category?: string;
  currentHeight?: number;
  onOpenDetail?: (data: MediaCardData) => void;
  onDelete?: (data: MediaCardData) => void;
  noBorder?: boolean;
  transparent?: boolean;
  width?: number;
  isPanel?: boolean;
}

const TimelineMediaCardInner = ({ data, category, currentHeight, onOpenDetail, onDelete, noBorder, transparent, isPanel }: TimelineMediaCardProps) => {
  const { isDarkMode } = useAppTheme();
  
  // 数据清洗与分类配色统一由 mediaCardView 提供（与收藏卡片同源）
  const subject = data.subject || data;
  const title = mediaCardTitle(data);
  const cover = mediaCardCover(data);
  const eps = subject?.eps || 'N/A';

  const themeClass = mediaCardThemeClass(category || data.category, isDarkMode, { transparent, noBorder });

  // 尺寸控制逻辑
  const sizeConfig = {
    width: '100%',
    showTags: false,
    titleLines: 1,
  };

  const handleDelete = (e: React.MouseEvent) => {
    e.stopPropagation();
    onDelete?.(data);
  };
  
  const h = currentHeight || 60; // 默认高
  const isTinyHeight = h < 40;            // 极限矮：需要缩小图标
  
  // 副标题（集数）策略：空间真正充裕时才显示

  // 动态尺寸计算
  const iconSize = isTinyHeight ? 12 : 16;
  // 选择类别图标占位
  const getCategoryIcon = () => mediaCardCategoryIcon(data.category, iconSize);

  const time = data.watch_time ?? data.start_time;
  const tooltipContent = `${title}${time ? ` - ${time}` : ''}`;

  // ==========================================
  // 2. 统一的 DOM 渲染结构
  // ==========================================
  const renderContent = () => {
    // 核心判断：如果是在 DraggablePanel 中渲染，使用宽宽度模式；否则使用窄宽度模式
    const isNarrowMode = !isPanel;

    // --- 模式 B：竖排文字模式 (在非 DraggablePanel 中渲染) ---
    if (isNarrowMode) {
      return (
        <div className="relative w-full h-full overflow-hidden group/spine">
          {/* A. 封面作为全量背景，撑满不留白 */}
          {cover ? (
            <Image
              src={cover || EMPTY_IMAGE}
              alt={title || ''}
              fill
              sizes="100vw"
              unoptimized
              loading="eager"
              referrerPolicy="no-referrer"
              className="absolute inset-0 w-full h-full object-cover transition-transform duration-500 group-hover/spine:scale-110"
            />
          ) : (
            <div className={`absolute inset-0 flex items-center justify-center ${isDarkMode ? 'bg-gray-800' : 'bg-gray-200'}`}>
              {getCategoryIcon()}
            </div>
          )}

          {/* B. 压黑背景遮罩，确保无论什么封面，白色文字都能看清 */}
          <div className="absolute inset-0 bg-black/40 group-hover/spine:bg-black/50 transition-colors" />

          {/* C. 居中的横排文字，根据高度自动调整行数 */}
          <div className="absolute inset-0 flex flex-col items-center justify-center px-1 py-0.5 pointer-events-none">
            {/* 根据高度决定文字行数 */}
            {h > 70 ? (
              // 高度足够，显示三行文字
              <span
                className="text-white text-[10px] md:text-xs font-bold leading-tight tracking-widest opacity-95 overflow-hidden text-center line-clamp-3"
                style={{
                  textShadow: '0 1px 3px rgba(0,0,0,0.8)', // 强阴影增加可读性
                  maxWidth: '90%', // 防止文字过长溢出格子
                }}
              >
                {title}
              </span>
            ) : h > 50 ? (
              // 高度适中，显示两行文字
              <span
                className="text-white text-[10px] md:text-xs font-bold leading-tight tracking-widest opacity-95 overflow-hidden text-center line-clamp-2"
                style={{
                  textShadow: '0 1px 3px rgba(0,0,0,0.8)', // 强阴影增加可读性
                  maxWidth: '90%', // 防止文字过长溢出格子
                }}
              >
                {title}
              </span>
            ) : (
              // 高度不足，显示单行文字
              <span
                className="text-white text-[10px] md:text-xs font-bold leading-none tracking-widest opacity-95 overflow-hidden truncate text-center"
                style={{
                  textShadow: '0 1px 3px rgba(0,0,0,0.8)', // 强阴影增加可读性
                  maxWidth: '90%', // 防止文字过长溢出格子
                }}
              >
                {title}
              </span>
            )}
          </div>

          {/* D. 悬浮删除按钮 (位于右侧居中) */}
          {onDelete && (
            <div className="absolute right-0 top-1/2 transform -translate-y-1/2 p-0.5 opacity-0 group-hover/spine:opacity-100 transition-opacity z-10">
              <ActionIcon
                icon={X}
                size="small"
                onClick={handleDelete}
                className="bg-black/60 text-white w-4 h-4 min-w-[16px]"
                style={{ border: 'none', color: 'white' }}
              />
            </div>
          )}
        </div>
      );
    }

    // --- 模式 A：横向图文模式 (在 DraggablePanel 中渲染) ---
    return (
      <div className="flex flex-row items-center h-full w-full overflow-hidden">
        {/* 封面：固定为 3:4 比例，靠左显示 */}
        <div className="h-full aspect-[3/4] flex-shrink-0 relative">
          {cover ? (
            <Image
              src={cover || EMPTY_IMAGE}
              alt={title || ''}
              fill
              sizes="(max-width: 768px) 25vw, 180px"
              unoptimized
              loading="eager"
              referrerPolicy="no-referrer"
              className="w-full h-full object-cover"
            />
          ) : (
            <div className={`w-full h-full flex items-center justify-center ${isDarkMode ? 'bg-gray-800' : 'bg-gray-100'}`}>
              {getCategoryIcon()}
            </div>
          )}
        </div>

        {/* 文字区域：横向正常显示，内部自动截断 */}
        <div className="flex flex-col flex-1 min-w-0 justify-center px-2 py-1">
          <h3 className={`font-medium text-xs truncate ${isDarkMode ? 'text-gray-200' : 'text-gray-900'}`} title={title}>
            {title}
          </h3>
          {h > 40 && (
             <span className="text-[10px] opacity-60 truncate mt-0.5">
               {time || (eps !== 'N/A' ? `${eps}集` : '')}
             </span>
          )}
        </div>
      </div>
    );
  };
  
  return (
    <Tooltip title={tooltipContent}>
      <div 
        className={`group flex flex-row overflow-hidden cursor-pointer
                    transition-all duration-300 group-hover:shadow-md z-10 rounded-lg
                    ${themeClass}`}
        style={{ width: sizeConfig.width, height: currentHeight }}
        onClick={() => onOpenDetail?.(data)}
      >
        {renderContent()}
      </div>
    </Tooltip>
  );
};

const arePropsEqual = (prev: TimelineMediaCardProps, next: TimelineMediaCardProps) => {
  if (prev.category !== next.category) return false;
  if (prev.currentHeight !== next.currentHeight) return false;
  if (prev.noBorder !== next.noBorder) return false;
  if (prev.transparent !== next.transparent) return false;
  if (prev.width !== next.width) return false;
  if (prev.isPanel !== next.isPanel) return false;

  const prevSubject = prev.data?.subject || prev.data;
  const nextSubject = next.data?.subject || next.data;
  if (prevSubject?.source !== nextSubject?.source) return false;
  if (prevSubject?.source_id !== nextSubject?.source_id) return false;
  if (prevSubject?.name_cn !== nextSubject?.name_cn) return false;
  if (prevSubject?.name !== nextSubject?.name) return false;
  if (prev.data?.watch_time !== next.data?.watch_time) return false;
  if (prev.data?.watch_day !== next.data?.watch_day) return false;
  if (prev.data?.title !== next.data?.title) return false;
  if (prev.data?.cover !== next.data?.cover) return false;
  if (prev.data?.category !== next.data?.category) return false;

  const prevImage = prevSubject?.images?.large;
  const nextImage = nextSubject?.images?.large;
  if (prevImage !== nextImage) return false;

  return true;
};

export const TimelineMediaCard = React.memo(TimelineMediaCardInner, arePropsEqual);
export default TimelineMediaCard;

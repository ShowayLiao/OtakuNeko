'use client';

import { useState } from 'react';

import { cn } from '@/lib/utils';

import { coverGradient, mediaAbbreviation } from './model';

interface MediaCoverProps {
  /** 真实封面；加载失败或缺失时回退为渐变色块 + 首字缩写。 */
  coverUrl: string | null;
  title: string;
  className?: string;
  textClassName?: string;
}

export function MediaCover({ coverUrl, title, className, textClassName }: MediaCoverProps) {
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const url = coverUrl && coverUrl.trim().length > 0 ? coverUrl : null;
  const showImage = url !== null && failedUrl !== url;
  const gradient = coverGradient(title);

  return (
    <div
      aria-hidden="true"
      className={cn(
        'relative flex flex-none select-none items-center justify-center overflow-hidden rounded-xl text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.35)]',
        className,
      )}
      style={{
        backgroundImage: `linear-gradient(145deg, ${gradient.from} 0%, ${gradient.to} 100%)`,
      }}
    >
      {showImage ? (
        // eslint-disable-next-line @next/next/no-img-element -- 封面来自任意 Provider 主机
        <img
          src={url}
          alt=""
          loading="lazy"
          decoding="async"
          referrerPolicy="no-referrer"
          className="absolute inset-0 h-full w-full object-cover"
          onError={() => setFailedUrl(url)}
        />
      ) : (
        <span className={cn('relative font-semibold leading-none tracking-tight', textClassName)}>
          {mediaAbbreviation(title)}
        </span>
      )}
    </div>
  );
}

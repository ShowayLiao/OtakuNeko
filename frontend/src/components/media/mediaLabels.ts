import type { EntityKind, MediaType } from '@/services/v2/types';

const MEDIA_TYPE_LABELS: Record<MediaType, string> = {
  anime: '动画',
  manga: '漫画',
  movie: '电影',
  tv: '剧集',
  book: '书籍',
  game: '游戏',
  music: '音乐',
  other: '其他',
};

const ENTITY_KIND_LABELS: Record<EntityKind, string> = {
  work: '作品',
  series: '系列',
  season: '季',
  episode: '集',
  edition: '版本',
  volume: '卷',
  chapter: '章',
  track: '曲目',
};

export function mediaTypeLabel(mediaType: MediaType): string {
  return MEDIA_TYPE_LABELS[mediaType] ?? '其他';
}

export function entityKindLabel(entityKind: EntityKind): string {
  return ENTITY_KIND_LABELS[entityKind] ?? '作品';
}

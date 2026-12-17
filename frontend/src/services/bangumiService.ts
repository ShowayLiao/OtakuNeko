
// 观看类型枚举
export enum WatchType {
  MEAL = 1,      // 饭点
  LEISURE = 2,   // 闲暇
  LONG_GRASS = 3, // 长草
  NEW = 4        // 新番
}

// 收藏信息接口
export interface CollectionInfo {
  id?: string;
  type?: number; // 收藏类型：1想看/2看过/3在看/4搁置/5抛弃
  rate?: number; // 用户评分 (0-10)
  comment?: string; // 用户评论
  private?: boolean; // 是否私有收藏
  tags?: string[]; // 用户自定义标签列表
  vol_status?: number; // 卷数状态
  ep_status?: number; // 集数状态
  subject_type?: number; // 条目类型
  source: string; // 数据来源：bangumi/douban
  source_id: string; // 原站ID（Bangumi ID或豆瓣ID）
  updated_at?: string; // 最后更新时间
  user_id: number; // 用户ID
}

// 条目信息接口
export interface SubjectTagInfo {
  name: string;
  count: number;
  total_cont?: number;
}

export interface SubjectInfoboxInfo {
  key: string;
  value: string;
}

export interface SubjectRatingInfo {
  score: number;
  count: number;
}

export interface SubjectCollectionStats {
  total: number;
}

export interface SubjectInfo {
  id: number; // 数据库自增主键
  name: string; // 条目原名
  name_cn?: string; // 条目中文名
  type: number; // 条目类型：1=书籍/2=动画/3=音乐/4=游戏/6=三次元
  source: string; // 数据来源：bangumi/douban
  source_id: string; // 原站ID（Bangumi ID或豆瓣ID）
  summary?: string; // 条目简介
  date?: string; // 发售/放送日期
  platform?: string; // 平台/类型（如TV、小说、Switch等）
  eps?: number; // 集数（针对动画）
  volumes?: number; // 卷数（针对书籍）
  images?: Record<string, string>; // 图片字典（支持多尺寸图片）
  image?: string; // 单个封面图片URL
  tags?: SubjectTagInfo[]; // 标签列表
  meta_tags?: string[]; // 官方元标签
  infobox?: SubjectInfoboxInfo[]; // 详细元数据（如作者、开发商等）
  rating?: SubjectRatingInfo; // 评分信息
  collection?: SubjectCollectionStats; // 收藏状态统计
  series?: boolean; // 是否为系列
  locked?: boolean; // 是否锁定
  nsfw?: boolean; // 是否不适合儿童
  air_time?: string | null; // 放送时间
  air_weekday?: number | null; // 放送星期 (1-7)
  last_sync?: string | null; // 最后同步时间
}

// 定义 Bangumi 日历数据类型
export interface BangumiItem {
  collection?: CollectionInfo | null; // 收藏信息
  subject: SubjectInfo; // 条目信息
  watch_day?: number; // 观看星期几
  watch_time?: string; // 观看时间
  duration?: number; // 观看周期
  watch_type?: WatchType; // 观看类型
}

// 后端返回的数据结构

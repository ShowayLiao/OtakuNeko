"use client";

import { Button, Input, Popover, Tag } from "antd";
import { Search } from "lucide-react";
import React, { useRef, useState } from "react";
import { MediaResultRow } from "@/components/media/MediaResultRow";
import { bangumiService } from "@/services/v2/bangumi";
import { catalogService } from "@/services/v2/catalog";
import { libraryService } from "@/services/v2/library";
import { openMediaDetail } from "@/services/media/detailController";
import { ApiError } from "@/services/v2/http";
import type { MediaSummary, MediaType } from "@/services/v2/types";
import styles from "./SearchBar.module.css";

export interface SearchResultItem {
  id: string;
  title: string;
  cover: string;
  score: number;
  tags: string[];
  hasCollection: boolean;
  source: string;
  sourceId: string | number;
  entityType?: string;
  catalogItem?: MediaSummary;
}

/** Fields every online candidate row needs, regardless of the provider. */
interface RemoteCandidateFields {
  provider_id: string;
  entity_type: string;
  external_id: string;
  media_type: string;
  entity_kind: string;
  title: string;
  language: string | null;
  release_year: number | null;
  score: number | null;
  cover_url: string | null;
  source_id: string;
}

interface RemoteCandidate {
  candidate: RemoteCandidateFields;
  /** "live" for the online API, "snapshot" for the offline archive. */
  freshness: string | null;
  /** Human label of the source that produced the row (registry driven). */
  sourceLabel: string;
}

/** Local hits below this count also search the Bangumi source as a fallback. */
const LOCAL_FALLBACK_THRESHOLD = 3;

const SearchPanelWrapper = ({ children }: { children: React.ReactNode }) => (
  <div
    role="dialog"
    aria-label="搜索动画"
    // The panel opens to the right of the trigger, so keep enough viewport
    // room for that offset plus the popover's own horizontal padding.
    style={{ width: "min(420px, calc(100vw - 100px))", padding: 4 }}
  >
    {children}
  </div>
);

interface SearchTriggerProps {
  onSelect?: (item: SearchResultItem) => void;
  /** Optional controlled state; the `+` menu opens the same panel. */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}

function formatRating(score: number): string {
  return Number.isInteger(score) ? String(score) : score.toFixed(1);
}

function toSearchContextItem(item: MediaSummary): SearchResultItem {
  return {
    id: item.media_id,
    title: item.title,
    cover: item.cover_url ?? "",
    score: item.community_rating?.score ?? 0,
    tags: [],
    hasCollection: false,
    source: "internal",
    sourceId: item.media_id,
    entityType: item.entity_kind,
    catalogItem: item,
  };
}

function remoteErrorText(status: string, errorCode: string | null): string {
  if (errorCode === "timeout" || status === "timeout")
    return "在线来源响应超时，可稍后重试";
  return "在线来源暂不可用";
}

function lookupErrorText(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.code) {
      case "timeout":
        return "在线来源响应超时，可稍后重试";
      case "provider_disabled":
        return "在线来源已停用";
      case "rate_limited":
        return "在线来源请求过于频繁，可稍后重试";
      default:
        return "在线来源暂不可用";
    }
  }
  return "在线来源暂时不可用";
}

const SearchTrigger = ({
  onSelect,
  open: controlledOpen,
  onOpenChange,
}: SearchTriggerProps) => {
  const [internalOpen, setInternalOpen] = useState(false);
  const [keyword, setKeyword] = useState("");
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [searchError, setSearchError] = useState(false);
  const [searchResults, setSearchResults] = useState<SearchResultItem[]>([]);
  const [collectionStates, setCollectionStates] = useState<
    Record<string, string>
  >({});
  const [remoteItems, setRemoteItems] = useState<RemoteCandidate[]>([]);
  const [remoteLoading, setRemoteLoading] = useState(false);
  const [remoteNotice, setRemoteNotice] = useState<string | null>(null);
  const [materializingId, setMaterializingId] = useState<string | null>(null);
  const [materializeError, setMaterializeError] = useState(false);
  const [cursor, setCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const dropdownRef = useRef<HTMLDivElement>(null);
  const requestRef = useRef(0);

  const open = controlledOpen ?? internalOpen;
  const setOpen = onOpenChange ?? setInternalOpen;

  const loadCollectionStates = async (items: SearchResultItem[]) => {
    const mediaIds = items.map((item) => item.id);
    if (!mediaIds.length) return;
    try {
      const result = await libraryService.lookup(mediaIds);
      setCollectionStates((current) => {
        const next = { ...current };
        for (const entry of result.items) next[entry.media_id] = entry.status;
        return next;
      });
    } catch {
      // The badge is optional; a failed lookup must not hide search results.
    }
  };

  const searchRemote = async (
    query: string,
    localItems: SearchResultItem[],
    token: number,
  ) => {
    setRemoteLoading(true);
    try {
      // Source order and materializability come from the provider registry, so a
      // newly registered source is searched here without a frontend change.
      const directory = await catalogService.lookupSources();
      const source = directory.items.find(
        (entry) => entry.catalog_persistence_allowed,
      );
      if (!source) {
        if (token === requestRef.current)
          setRemoteNotice("未启用可用的在线来源");
        return;
      }
      const sourceLabel = source.label || source.provider_id;
      const rows: RemoteCandidate[] = [];
      if (source.provider_id === "bangumi") {
        const result = await bangumiService.search({
          query,
          source_id: source.source_id,
          limit: 10,
        });
        if (token !== requestRef.current) return;
        if (result.status !== "ok" || result.error_code) {
          setRemoteItems([]);
          setRemoteNotice(remoteErrorText(result.status, result.error_code));
          return;
        }
        const localExternalIds = new Set(
          localItems
            .map((item) => item.catalogItem?.bangumi_id)
            .filter((value): value is string => Boolean(value)),
        );
        const seen = new Set<string>();
        for (const candidate of result.items) {
          if (
            localExternalIds.has(candidate.external_id) ||
            seen.has(candidate.external_id)
          )
            continue;
          seen.add(candidate.external_id);
          rows.push({ candidate, freshness: result.freshness, sourceLabel });
        }
      } else {
        const result = await catalogService.searchSource({
          source_id: source.source_id,
          query,
          limit: 10,
        });
        if (token !== requestRef.current) return;
        const seen = new Set<string>();
        for (const candidate of result.items) {
          if (seen.has(candidate.external_id)) continue;
          seen.add(candidate.external_id);
          rows.push({ candidate, freshness: null, sourceLabel });
        }
      }
      setRemoteItems(rows);
      setRemoteNotice(rows.length ? null : "在线来源没有更多匹配结果");
    } catch (caught) {
      if (token === requestRef.current) {
        setRemoteItems([]);
        setRemoteNotice(lookupErrorText(caught));
      }
    } finally {
      if (token === requestRef.current) setRemoteLoading(false);
    }
  };

  const handleSearch = async (loadMore = false) => {
    const query = keyword.trim();
    if (!query && !loadMore) return;
    const token = loadMore ? requestRef.current : ++requestRef.current;
    setSearchError(false);
    setMaterializeError(false);
    if (loadMore) setLoadingMore(true);
    else {
      setLoading(true);
      setRemoteItems([]);
      setRemoteNotice(null);
      setRemoteLoading(false);
    }

    try {
      const result = await catalogService.searchLocal({
        query,
        limit: 10,
        cursor: loadMore ? (cursor ?? undefined) : undefined,
      });
      if (token !== requestRef.current) return;
      const contextItems = result.items.map(toSearchContextItem);
      setSearchResults((current) =>
        loadMore ? [...current, ...contextItems] : contextItems,
      );
      setCursor(result.next_cursor);
      setHasMore(result.next_cursor !== null);
      void loadCollectionStates(contextItems);
      if (!loadMore && contextItems.length < LOCAL_FALLBACK_THRESHOLD) {
        void searchRemote(query, contextItems, token);
      }
    } catch {
      if (token !== requestRef.current) return;
      setSearchError(true);
      if (!loadMore) setSearchResults([]);
      setHasMore(false);
    } finally {
      if (token === requestRef.current) {
        setLoading(false);
        setLoadingMore(false);
      }
    }
  };

  const handleScroll = (event: React.UIEvent<HTMLDivElement>) => {
    const target = event.currentTarget;
    if (
      target.scrollHeight - target.scrollTop - target.clientHeight < 50 &&
      hasMore &&
      !loadingMore
    ) {
      void handleSearch(true);
    }
  };

  const handleResultSelect = (item: SearchResultItem) => {
    onSelect?.(item);
    setOpen(false);
    setKeyword("");
  };

  const handleRemoteSelect = async (candidate: RemoteCandidateFields) => {
    if (materializingId) return;
    setMaterializeError(false);
    setMaterializingId(candidate.external_id);
    try {
      // C2-light: materialize the platform candidate into the local catalog,
      // then reuse the existing local media reference path. No library item.
      const materialized = await catalogService.materializeExternalRef({
        provider: candidate.provider_id,
        entity_type: candidate.entity_type,
        external_id: candidate.external_id,
        language: candidate.language ?? undefined,
      });
      handleResultSelect(toSearchContextItem(materialized.media));
    } catch {
      setMaterializeError(true);
    } finally {
      setMaterializingId(null);
    }
  };

  const content = (
    <SearchPanelWrapper>
      <div style={{ display: "flex", gap: 8, marginBottom: 8 }}>
        <Input
          aria-label="搜索媒体"
          placeholder="搜索媒体名称"
          value={keyword}
          onChange={(event) => setKeyword(event.target.value)}
          onPressEnter={() => void handleSearch()}
          style={{ flex: 1 }}
        />
        <Button
          type="primary"
          onClick={() => void handleSearch()}
          loading={loading}
        >
          搜索
        </Button>
      </div>
      <div
        ref={dropdownRef}
        onScroll={handleScroll}
        style={{ maxHeight: 320, overflowY: "auto", padding: 2 }}
      >
        {searchError && searchResults.length === 0 ? (
          <div
            role="alert"
            style={{
              padding: 16,
              textAlign: "center",
              color: "var(--ant-color-error, #b42318)",
              fontSize: 12,
            }}
          >
            搜索失败，请检查服务连接后重试。
          </div>
        ) : searchResults.length ||
          remoteItems.length ||
          remoteLoading ||
          remoteNotice ? (
          <>
            {searchResults.length ? (
              <div className="media-result-list">
                {searchResults.map((item) => {
                  const media = item.catalogItem;
                  const rating = media?.community_rating;
                  return (
                    <MediaResultRow
                      key={item.id}
                      title={media?.display_title ?? item.title}
                      coverUrl={media?.cover_url ?? null}
                      mediaType={media?.media_type}
                      badge={
                        collectionStates[item.id] ? (
                          <Tag color="success">已收藏</Tag>
                        ) : undefined
                      }
                      selectLabel="加入引用"
                      onSelect={() => handleResultSelect(item)}
                      meta={
                        media ? (
                          <>
                            <Tag>
                              {media.media_type} · {media.entity_kind}
                            </Tag>
                            {media.release_year ? (
                              <Tag>{media.release_year}</Tag>
                            ) : null}
                            {rating ? (
                              <span className="media-result-row__rating">
                                ★ {formatRating(rating.score)}
                              </span>
                            ) : null}
                          </>
                        ) : undefined
                      }
                      actions={
                        <Button
                          size="small"
                          type="text"
                          onClick={() => {
                            // 详情弹窗是全局浮层：先收起搜索面板，避免它
                            // 留在弹窗背后。
                            setOpen(false);
                            openMediaDetail(item.id);
                          }}
                        >
                          详情
                        </Button>
                      }
                    />
                  );
                })}
              </div>
            ) : null}
            {remoteLoading ? (
              <div
                style={{
                  padding: 8,
                  textAlign: "center",
                  fontSize: 12,
                  color: "var(--ant-color-text-tertiary, #999)",
                }}
              >
                正在检索在线候选…
              </div>
            ) : null}
            {remoteItems.length ? (
              <div style={{ marginTop: searchResults.length ? 8 : 0 }}>
                <div
                  style={{
                    padding: "2px 4px 4px",
                    fontSize: 11,
                    color: "var(--ant-color-text-tertiary, #999)",
                  }}
                >
                  在线候选（加入引用时会保存到本地媒体库）
                </div>
                <div className="media-result-list">
                  {remoteItems.map(({ candidate, freshness, sourceLabel }) => (
                    <MediaResultRow
                      key={`${candidate.source_id}:${candidate.external_id}`}
                      title={candidate.title}
                      coverUrl={candidate.cover_url ?? null}
                      mediaType={candidate.media_type as MediaType}
                      selectLabel="加入引用"
                      onSelect={() => void handleRemoteSelect(candidate)}
                      meta={
                        <>
                          <Tag>
                            {candidate.media_type} · {candidate.entity_kind}
                          </Tag>
                          <Tag>
                            {freshness === null
                              ? sourceLabel
                              : freshness === "snapshot"
                                ? "离线快照"
                                : "在线"}
                          </Tag>
                          {candidate.release_year ? (
                            <Tag>{candidate.release_year}</Tag>
                          ) : null}
                          {typeof candidate.score === "number" ? (
                            <span className="media-result-row__rating">
                              ★ {formatRating(candidate.score)}
                            </span>
                          ) : null}
                        </>
                      }
                      actions={
                        <span
                          style={{
                            fontSize: 11,
                            color: "var(--ant-color-text-tertiary, #999)",
                          }}
                        >
                          {materializingId === candidate.external_id
                            ? "加入中…"
                            : ""}
                        </span>
                      }
                    />
                  ))}
                </div>
              </div>
            ) : null}
            {remoteNotice ? (
              <div
                style={{
                  padding: 8,
                  textAlign: "center",
                  fontSize: 12,
                  color: "var(--ant-color-text-tertiary, #999)",
                }}
              >
                {remoteNotice}
              </div>
            ) : null}
            {materializeError ? (
              <div
                role="alert"
                style={{
                  padding: 8,
                  textAlign: "center",
                  color: "var(--ant-color-error, #b42318)",
                  fontSize: 12,
                }}
              >
                加入引用失败，请稍后重试。
              </div>
            ) : null}
          </>
        ) : (
          <div
            style={{
              padding: 16,
              textAlign: "center",
              color: "var(--ant-color-text-tertiary, #999)",
              fontSize: 12,
            }}
          >
            {keyword.trim() ? "没有搜索结果" : "请输入搜索关键词"}
          </div>
        )}
        {searchError && searchResults.length > 0 ? (
          <div
            role="alert"
            style={{
              padding: 8,
              textAlign: "center",
              color: "var(--ant-color-error, #b42318)",
              fontSize: 12,
            }}
          >
            加载失败，请重试。
          </div>
        ) : null}
        {loadingMore ? (
          <div style={{ padding: 8, textAlign: "center", fontSize: 12 }}>
            加载中…
          </div>
        ) : null}
      </div>
    </SearchPanelWrapper>
  );

  return (
    <Popover
      content={content}
      trigger="click"
      open={open}
      onOpenChange={setOpen}
      placement="topLeft"
      arrow={false}
      autoAdjustOverflow
    >
      <button
        type="button"
        className={`${styles.trigger} ${open ? styles.triggerActive : ""}`}
        aria-label="搜索动画"
        aria-haspopup="dialog"
        aria-expanded={open}
        title="搜索动画：从媒体库中选择动画/作品作为参考"
      >
        <Search size={16} aria-hidden="true" />
        <span className={styles.label}>搜索动画</span>
      </button>
    </Popover>
  );
};

export default SearchTrigger;

"use client";

/**
 * TMDB-specific section rendered inside the shared media detail window.
 *
 * The shared read model already carries poster/title/summary/rating; this
 * section adds the provider-only facts (origin countries, show type, runtime)
 * and the lazy per-season/episode browser required for TV works. It only shows
 * TMDB data: the explicit "import to library" action is owned by the shared
 * detail footer, and automatic persistence stays disabled by the storage policy.
 */

import { Alert, Button, Select, Spin } from "antd";
import { useEffect, useState } from "react";

import { ExpandableText } from "@/components/media/ExpandableText";
import {
  TMDB_ATTRIBUTION,
  TMDB_ATTRIBUTION_URL,
  tmdbErrorMessage,
  tmdbService,
  type TmdbSeason,
  type TmdbWorkDetail,
} from "@/services/v2/tmdb";

/** Approved, unmodified TMDB logo (blue short) for attribution. */
const TMDB_LOGO_URL =
  "https://www.themoviedb.org/assets/2/v4/logos/v2/blue_short-8e7b30f73a4020692ccca9c88bafe5dcb6f8a62a4c6bc55cd9ba82bb2cd95f6c.svg";

function seasonLabel(seasonNumber: number, name: string | null): string {
  const genericName = name === null || name === "" || name === `Season ${seasonNumber}`;
  if (seasonNumber === 0) {
    return genericName ? "特别篇（第 0 季）" : `特别篇 · ${name}`;
  }
  return genericName ? `第 ${seasonNumber} 季` : `第 ${seasonNumber} 季 · ${name}`;
}

export function TmdbCandidatePreview({ detail }: { detail: TmdbWorkDetail }) {
  const seasons = [...detail.seasons].sort((a, b) => a.season_number - b.season_number);
  const hasSeasons = detail.media_type === "tv" && seasons.length > 0;
  const initialSeasonNumber =
    seasons.find((season) => season.season_number === 1)?.season_number ??
    seasons.find((season) => season.season_number === 0)?.season_number ??
    seasons[0]?.season_number ??
    null;

  const [seasonNumber, setSeasonNumber] = useState<number | null>(initialSeasonNumber);
  const [reloadToken, setReloadToken] = useState(0);
  const [request, setRequest] = useState<{
    key: string;
    season: TmdbSeason | null;
    message: string | null;
  } | null>(null);
  const requestKey =
    seasonNumber === null ? null : `${detail.external_id}:${seasonNumber}:${reloadToken}`;

  useEffect(() => {
    if (seasonNumber === null || requestKey === null) return;
    let active = true;
    void tmdbService
      .getSeason({ external_id: detail.external_id, season_number: seasonNumber })
      .then((result) => {
        if (active) setRequest({ key: requestKey, season: result, message: null });
      })
      .catch((caught) => {
        if (active) {
          setRequest({
            key: requestKey,
            season: null,
            message: tmdbErrorMessage(caught),
          });
        }
      });
    return () => {
      active = false;
    };
  }, [detail.external_id, seasonNumber, requestKey]);

  // The response only belongs to the current season/retry; anything else is stale.
  const settled = request !== null && request.key === requestKey;
  const loading = requestKey !== null && !settled;
  const season = settled ? request.season : null;
  const error = settled ? request.message : null;

  const factItems = [
    detail.show_type ? `节目类型：${detail.show_type}` : null,
    detail.origin_countries.length > 0
      ? `产地：${detail.origin_countries.join(" / ")}`
      : null,
    detail.runtime_minutes !== null ? `片长：${detail.runtime_minutes} 分钟` : null,
  ].filter((item): item is string => item !== null);

  const episodes = season
    ? [...season.episodes].sort((a, b) => a.episode_number - b.episode_number)
    : [];

  return (
    <section className="media-detail__section" data-testid="tmdb-candidate-preview">
      <div className="media-detail__section-head">
        <h3 className="media-detail__section-title">TMDB 作品资料</h3>
      </div>

      {factItems.length > 0 ? (
        <div className="media-detail__genres">
          {factItems.map((item) => (
            <span key={item}>{item}</span>
          ))}
        </div>
      ) : null}

      {detail.media_type === "tv" ? (
        <div className="flex flex-col gap-3">
          <div className="media-detail__section-head">
            <h3 className="media-detail__section-title">季与集</h3>
            {hasSeasons ? (
              <Select
                aria-label="选择 TMDB 季"
                data-testid="tmdb-season-select"
                className="w-56"
                size="small"
                value={seasonNumber ?? undefined}
                options={seasons.map((item) => ({
                  value: item.season_number,
                  label: seasonLabel(item.season_number, item.name),
                }))}
                onChange={(value: number) => setSeasonNumber(value)}
              />
            ) : null}
          </div>

          {!hasSeasons ? (
            <p
              className="m-0 text-sm"
              data-testid="tmdb-season-empty"
              style={{ color: "var(--text-secondary)" }}
            >
              TMDB 未提供季信息。
            </p>
          ) : loading ? (
            <div className="py-3 text-center">
              <Spin size="small" />
            </div>
          ) : error ? (
            <div className="flex flex-col gap-2">
              <Alert
                type="error"
                showIcon
                message={error}
                data-testid="tmdb-season-error"
              />
              <div>
                <Button size="small" onClick={() => setReloadToken((token) => token + 1)}>
                  重试
                </Button>
              </div>
            </div>
          ) : episodes.length === 0 ? (
            <p
              className="m-0 text-sm"
              data-testid="tmdb-season-empty"
              style={{ color: "var(--text-secondary)" }}
            >
              该季暂无剧集数据。
            </p>
          ) : (
            <>
              <div className="flex flex-wrap gap-2 text-xs" style={{ color: "var(--ds-text-secondary)" }}>
                <span>{seasonLabel(seasonNumber ?? 0, season?.name ?? null)}</span>
                <span>{episodes.length} 集</span>
                {season?.air_date ? <span>首播 {season.air_date}</span> : null}
              </div>
              <ol className="m-0 flex list-none flex-col gap-2 p-0" data-testid="tmdb-episode-list">
                {episodes.map((episode) => (
                  <li
                    key={`${episode.season_number}-${episode.episode_number}`}
                    className="rounded-md border p-2"
                    style={{ borderColor: "var(--border-subtle)" }}
                    data-testid={`tmdb-episode-${episode.episode_number}`}
                  >
                    <div className="flex flex-wrap items-baseline gap-2 text-sm">
                      <span className="font-medium">
                        {episode.episode_number}. {episode.name ?? "未命名剧集"}
                      </span>
                      {episode.air_date ? (
                        <span className="text-xs" style={{ color: "var(--ds-text-secondary)" }}>{episode.air_date}</span>
                      ) : null}
                      {episode.runtime_minutes !== null ? (
                        <span className="text-xs" style={{ color: "var(--ds-text-secondary)" }}>
                          {episode.runtime_minutes} 分钟
                        </span>
                      ) : null}
                      {episode.rating !== null ? (
                        <span className="media-result-row__rating text-xs">
                          ★ {episode.rating.toFixed(1)}
                        </span>
                      ) : null}
                    </div>
                    {episode.overview ? (
                      <ExpandableText
                        text={episode.overview}
                        lines={2}
                        className="media-detail__text mt-1 text-xs"
                      />
                    ) : null}
                  </li>
                ))}
              </ol>
            </>
          )}
        </div>
      ) : null}

      <div
        className="flex flex-wrap items-center gap-2 text-xs"
        data-testid="tmdb-attribution"
        style={{ color: "var(--text-secondary)" }}
      >
        <img
          src={TMDB_LOGO_URL}
          alt="TMDB"
          height={14}
          loading="lazy"
          referrerPolicy="no-referrer"
        />
        <span>{TMDB_ATTRIBUTION}</span>
        <a href={TMDB_ATTRIBUTION_URL} target="_blank" rel="noreferrer noopener">
          themoviedb.org
        </a>
      </div>
    </section>
  );
}

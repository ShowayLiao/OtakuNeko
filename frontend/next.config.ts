import type { NextConfig } from "next";
import { execFileSync } from "node:child_process";

const nextConfig: NextConfig = {
  // ---------------------------------------------------------
  // 1. 核心修改：开启 Standalone 模式
  // 这会让 Next.js 构建时自动分析依赖，只打包必要文件，大幅减小 Docker 体积
  // ---------------------------------------------------------
  output: "standalone",
  async headers() {
    // Build the trusted frame and its exact script hash together for dev and production.
    const policy = execFileSync(process.execPath, ["src/features/Artifacts/runtime/build.mjs"], {
      encoding: "utf8",
    }).trim();
    if (!policy.startsWith("default-src 'none'")) throw new Error("Missing artifact frame policy");
    return [{
      source: "/artifact-frame.html",
      headers: [
        { key: "Content-Security-Policy", value: policy },
        { key: "X-Content-Type-Options", value: "nosniff" },
        { key: "Cache-Control", value: "no-store" },
        { key: "Referrer-Policy", value: "no-referrer" },
        { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=(), usb=(), clipboard-read=(), clipboard-write=(), fullscreen=()" },
      ],
    }];
  },
  // Give Playwright an isolated dev build so it can run beside a developer's
  // existing Next.js server without sharing the .next/dev lock.
  distDir: process.env.PLAYWRIGHT_TEST === "1" ? ".next-playwright" : ".next",

  /* config options here */
  reactCompiler: true,
  devIndicators: process.env.PLAYWRIGHT_TEST === "1" ? false : undefined,
  experimental: {
    optimizePackageImports: ["@lobehub/ui", "antd", "lucide-react"],
  },
  
  images: {
    remotePatterns: [
      {
        protocol: 'https',
        hostname: 'picsum.photos',
      },
      {
        protocol: 'https',
        hostname: 'lain.bgm.tv',
      },
      {
        protocol: 'https',
        hostname: '**.doubanio.com',
      },
    ],
  },

  // `/api/v2/*` is proxied by `src/app/api/[...path]/route.ts` (and
  // `server.mjs`) instead of a rewrite: a rewrite changes the upstream Host,
  // which breaks the backend's exact Host/Origin CSRF check, and it cannot
  // distinguish a local browser from a remote one for setup/session routes.
};

export default nextConfig;

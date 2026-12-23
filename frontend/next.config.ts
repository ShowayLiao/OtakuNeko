import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // ---------------------------------------------------------
  // 1. 核心修改：开启 Standalone 模式
  // 这会让 Next.js 构建时自动分析依赖，只打包必要文件，大幅减小 Docker 体积
  // ---------------------------------------------------------
  output: "standalone",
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

import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./lab.css";

export const metadata: Metadata = {
  title: "L2 声明式界面 · 本地原型",
  description:
    "GenUI L2 本地演示原型：本地 mock 数据，不发送给 Agent，不接入真实后端。",
};

export default function LabRootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}

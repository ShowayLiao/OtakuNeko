import type { Metadata } from "next";
import "./globals.css";
import "./design-tokens.css";
import { LobeProvider } from "@/components/providers/LobeProvider";
import { APPLayout } from "./APPLayout";

export const metadata: Metadata = {
  title: "NekoMeow",
  description: "AI-powered media & entertainment dashboard",
  icons: {
    icon: [
      { url: "/icons/nekomeow-icon.svg", type: "image/svg+xml" },
      { url: "/icons/nekomeow-icon.png", type: "image/png" },
    ],
  },
};
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    // 关键：html 和 body 必须设为 h-full (height: 100%)
    <html lang="en" className="h-full" suppressHydrationWarning>
      <body className="antialiased h-full m-0 p-0 overflow-hidden">
        <script
          dangerouslySetInnerHTML={{
            __html: `
              (function() {
                try {
                  const savedTheme = localStorage.getItem('theme');
                  if (savedTheme) {
                    document.documentElement.setAttribute('data-theme', savedTheme);
                  }
                  const appearance = localStorage.getItem('APP_THEME_APPEARANCE') || 'auto';
                  const dark =
                    appearance === 'dark' ||
                    (appearance === 'auto' &&
                      window.matchMedia('(prefers-color-scheme: dark)').matches);
                  document.documentElement.setAttribute('data-appearance', dark ? 'dark' : 'light');
                } catch (e) {}
              })();
            `,
          }}
        />
        <LobeProvider>
          <APPLayout maxWidth="full" padding="lg" className="h-full">
            {children}
          </APPLayout>
        </LobeProvider>
      </body>
    </html>
  );
}

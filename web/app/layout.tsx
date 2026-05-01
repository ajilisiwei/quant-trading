import type { Metadata } from "next";
import "./globals.css";
import { Providers } from "@/components/Providers";
import { AppShell } from "@/components/layouts/AppShell";
import { TokenGate } from "@/components/TokenGate";

export const metadata: Metadata = {
  title: "Quant Terminal",
  description: "Local quant trading control room — paper account",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="zh-CN" className="dark">
      <head>
        {/* Geist 字体 */}
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link
          rel="preconnect"
          href="https://fonts.gstatic.com"
          crossOrigin="anonymous"
        />
        <link
          href="https://fonts.googleapis.com/css2?family=Geist:wght@400;500;600&family=Geist+Mono:wght@400;500;600&display=swap"
          rel="stylesheet"
        />
      </head>
      <body>
        <Providers>
          <TokenGate>
            <AppShell>{children}</AppShell>
          </TokenGate>
        </Providers>
      </body>
    </html>
  );
}

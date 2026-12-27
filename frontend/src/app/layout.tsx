import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-jetbrains-mono",
});

export const metadata: Metadata = {
  title: "Tidal RCA Console — AI Job Failure Investigator",
  description:
    "Production-grade Tidal Job Scheduler Failure Root Cause Analysis AI Agent with LangGraph, FastMCP, Defense-in-Depth Guardrails, and HITL Approval.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`${inter.variable} ${jetbrainsMono.variable} dark`}>
      <body className="min-h-screen bg-[#090d16] text-[#e6edf7] antialiased">
        {children}
      </body>
    </html>
  );
}

import type { Metadata } from "next"
import { Figtree, Geist_Mono } from "next/font/google"
import "./globals.css"

// next/font copies the fonts into the build: the VDI never needs the internet for them
const figtree = Figtree({ subsets: ["latin"], variable: "--font-figtree", weight: ["400", "500", "600", "700"] })
const mono = Geist_Mono({ subsets: ["latin"], variable: "--font-geist-mono", weight: ["400", "500"] })

// Set the title and description the browser uses for this app.
export const metadata: Metadata = {
  title: "CCLA AI - Statics Daily Oversight",
  description: "Daily statics review: System 1 documents, System 2 snapshots and Mission Control, in one view.",
  icons: { icon: "/brand/icon.svg" },
}

// Wrap every screen in the same page layout and fonts.
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className={`${figtree.variable} ${mono.variable} font-sans`}>{children}</body>
    </html>
  )
}

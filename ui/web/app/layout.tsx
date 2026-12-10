import type { Metadata } from "next"
import { IBM_Plex_Mono, IBM_Plex_Sans } from "next/font/google"
import "./globals.css"

// next/font copies the fonts into the build: the VDI never needs the internet for them
const plex = IBM_Plex_Sans({ subsets: ["latin"], variable: "--font-plex", weight: ["300", "400", "500", "600"] })
const mono = IBM_Plex_Mono({ subsets: ["latin"], variable: "--font-plex-mono", weight: ["400", "500"] })

// Set the title and description the browser uses for this app.
export const metadata: Metadata = {
  title: "CCLA AI - Operations tools",
  description: "Daily operations tools for CCLA × FNZ.",
  icons: { icon: "/brand/icon.svg" },
}

// Wrap every screen in the same page layout and fonts.
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className={`${plex.variable} ${mono.variable} font-sans`}>{children}</body>
    </html>
  )
}

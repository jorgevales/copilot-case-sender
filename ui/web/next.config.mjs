// Built once on a laptop into plain files (ui/static); the VDI only serves them with ui/server.py (no Node there).
// Build a finished copy the VDI can serve and connect development previews to the local program.
export default {
  output: "export",
  images: { unoptimized: true },
  devIndicators: false,
  // `npm run dev` on a laptop: the API comes from `python ui/server.py` on 8765
  ...(process.env.NODE_ENV === "development"
    ? { rewrites: async () => [{ source: "/api/:path*", destination: "http://127.0.0.1:8765/api/:path*" }] }
    : {}),
}

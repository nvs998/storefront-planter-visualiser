import type { NextConfig } from "next";

// Static export: the pipeline runs offline and writes public/data; Vercel only serves files.
const nextConfig: NextConfig = {
  output: "export",
  images: { unoptimized: true },
};

export default nextConfig;

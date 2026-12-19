import type { Metadata } from "next";
import { PRODUCTION_ORIGIN } from "@/lib/site-config";
import WallCheck from "../wall-check";

const title = "DXF wall gap checker · 300 mm example";
const description = "Run two floor plans through a DXF reader. See why an open wall blocks export and download the closed plan with its inspection report.";
const url = PRODUCTION_ORIGIN + "/try/en";
const images = [PRODUCTION_ORIGIN + "/opengraph-image"];

export const metadata: Metadata = {
  title, description,
  alternates: { canonical: url, languages: { en: url, ko: PRODUCTION_ORIGIN + "/try" } },
  openGraph: { title, description, url, images, locale: "en_US" },
  twitter: { card: "summary_large_image", title, description, images },
};

export default function EnglishDemo() {
  return <WallCheck initialEnglish />;
}

import type { Metadata } from "next";
import { PRODUCTION_ORIGIN } from "@/lib/site-config";
import WallCheck from "./wall-check";

const title = "300 mm Wall Gap · DXF Check";
const description = "벽이 끊긴 평면도와 닫힌 평면도를 직접 검사하세요. Test two DXF floor plans without uploading a file.";
const url = PRODUCTION_ORIGIN + "/try";
const images = [PRODUCTION_ORIGIN + "/opengraph-image"];

export const metadata: Metadata = {
  title, description, alternates: { canonical: url, languages: { ko: url, en: url + "/en" } },
  openGraph: { title, description, url, images },
  twitter: { card: "summary_large_image", title, description, images },
};

export default function TryPage() {
  return <WallCheck />;
}

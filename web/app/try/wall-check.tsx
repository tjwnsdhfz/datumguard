"use client";

import Link from "next/link";
import { useState, useSyncExternalStore } from "react";
import { apiPostJson } from "@/lib/api-client";
import plan from "./plan.json";
import s from "./wall.module.css";

const repo = "https://github.com/tjwnsdhfz/datumguard";
const notebook = "https://colab.research.google.com/gist/tjwnsdhfz/e360ceacbdd4a4d3862c7a8faaaef071/datumguard-cad-checks.ipynb";

function subscribeLanguage(change: () => void) {
  window.addEventListener("languagechange", change);
  return () => window.removeEventListener("languagechange", change);
}

type Kind = "gap" | "closed";
type Check = { state: "idle" | "pending" | "error" | "blocked" } |
  { state: "passed"; zip: string };
type Reply = {
  status: string;
  violations: { code: string }[];
  summary: { gross_area_m2: number; summary_source: string };
  bundle_base64?: string;
};

// Only the coordinates of the north wall endpoint change between requests.
async function check(kind: Kind): Promise<Check> {
  const walls = plan.walls.map(wall => wall.id === "wall-north"
    ? { ...wall, end: [kind === "gap" ? 300 : 0, 8000] } : wall);
  const data = await apiPostJson<Reply>("/api/v1/architecture/designs/run",
    { ...plan, walls }, { timeoutMs: 90000 });
  if (data.summary?.summary_source !== "independent_serialized_dxf_remeasurement")
    return { state: "error" };
  if (kind === "gap" && data.status === "failed_verification" && !data.bundle_base64 &&
    data.violations.some(v => v.code === "DG_ARCH_EXTERIOR_OPEN"))
    return { state: "blocked" };
  if (kind === "closed" && data.status === "passed" && data.summary.gross_area_m2 === 96 &&
    data.violations.length === 0 && data.bundle_base64?.startsWith("UEsD"))
    return { state: "passed", zip: data.bundle_base64 };
  return { state: "error" };
}

function Drawing({ gap, label }: { gap: boolean; label: string }) {
  const accent = gap ? "#ff9b70" : "#70e4bb";
  return <svg viewBox="0 0 520 230" role="img" aria-label={label} className={s.drawing}>
    <defs>
      <pattern id={gap ? "grid-a" : "grid-b"} width="20" height="20" patternUnits="userSpaceOnUse">
        <path d="M20 0H0V20" stroke="#355058" strokeWidth="0.8" fill="none" />
      </pattern>
    </defs>
    <rect width="520" height="230" fill={gap ? "url(#grid-a)" : "url(#grid-b)"} />
    <g fill="none" stroke="#d8eae8">
      <path d={gap ? "M54 36V196H294V36H60" : "M54 36V196H294V36Z"} strokeWidth="4" />
      <path d="M54 204v14m240-14v14m-240-7h77m86 0h77M45 36H29m16 160H29m7 0v-53m0-54V36" />
      <path d="M49 216l10-10m230 10 10-10M31 41l10-10M31 201l10-10"/>
    </g>
    <g textAnchor="middle" fill="#d8eae8" fontSize="15">
      <text x="174" y="216">12 000</text>
      <text transform="translate(41 116) rotate(-90)">8 000</text>
      <text x="174" y="122" fontSize="18">12 × 8 m</text>
    </g>
    <g stroke={accent} fill="none">
      <circle cx="57" cy="36" r="18" strokeWidth="2" />
      <path d="M74 29L103 14H322L348 46" strokeDasharray="4 4" />
      <rect x="348" y="46" width="144" height="144" fill="#11272c" />
      <path d={gap ? "M386 162V94M428 94H476" : "M386 162V94H476"} strokeWidth="13" />
      {gap && <path d="M386 84V63m42 21V63m-42 8h42m-36-4-6 4 6 4m30-8 6 4-6 4" />}
    </g>
    <text x="402" y="140" fill={accent} fontSize="18">{gap ? "300 mm" : "0 mm"}</text>
    <text x="420" y="212" textAnchor="middle" fontSize="14" fill="#baced0">DETAIL ×7</text>
  </svg>;
}

export default function WallCheck({ initialEnglish = false }: { initialEnglish?: boolean }) {
  const browserEnglish = useSyncExternalStore(
    subscribeLanguage,
    () => !!navigator.language && !/^ko(?:-|$)/i.test(navigator.language),
    () => initialEnglish,
  );
  const [override, setEn] = useState<boolean>();
  const en = override ?? (initialEnglish || browserEnglish);
  const t = (ko: string, english: string) => en ? english : ko;
  const [results, setResults] = useState<Record<Kind, Check>>({
    gap: { state: "idle" }, closed: { state: "idle" },
  });
  const busy = Object.values(results).some(r => r.state === "pending");
  async function run(kind: Kind) {
    if (busy) return;
    setResults(prev => ({ ...prev, [kind]: { state: "pending" } }));
    try {
      const response = await check(kind);
      setResults(prev => ({ ...prev, [kind]: response }));
    } catch {
      setResults(prev => ({ ...prev, [kind]: { state: "error" } }));
    }
  }

  return <main lang={en ? "en" : "ko"} className={s.page}>
    <div className={s.wrap}>
      <header className={s.top}>
        <Link href="/case-study" className={s.brand}>DatumGuard</Link>
        <button type="button" onClick={() => setEn(!en)}>{en ? "한국어" : "EN"}</button>
        <a href={repo}>GitHub ↗</a>
      </header>
      <section className={s.intro}>
        <span>01–02　/　DXF　·　mm</span>
        <h1>{t("벽이 300 mm 끊기면?", "What if a wall stops 300 mm short?")}</h1>
        <p>{t("두 평면도의 왼쪽 위 모서리를 비교해 보세요. 검사 버튼을 누르면 서버가 예제 DXF를 만들고 다시 열어 벽이 이어지는지 확인합니다.",
          "Compare the top left corners. Run each check to generate a sample DXF and have a separate reader reopen it and test the wall connections.")}</p>
        <small>{t("설치·로그인·파일 업로드 없이 실행할 수 있습니다.", "No install, sign-in or upload needed.")}</small>
      </section>
      <div className={s.pair}>
        {(["gap", "closed"] as const).map((kind, index) => {
          const gap = kind === "gap";
          const title = gap ? t("벽이 끊긴 도면", "Open corner") : t("벽을 이은 도면", "Closed corner");
          const r = results[kind];
          const status = r.state === "blocked" ? t("내보내기 차단", "Export blocked") :
            r.state === "passed" ? t("검사 통과", "Passed") :
            r.state === "error" ? t("요청 실패", "Request failed") :
            r.state === "pending" ? t("검사 중", "Checking") : "";
          const checked = r.state === "blocked" || r.state === "passed";
          const other = gap ? "closed" : "gap";
          return <section key={kind} className={s.panel} aria-labelledby={"plan-" + kind}>
            <h2 id={"plan-" + kind}>
              <span>0{index+1}</span>{title}
              {status && <small data-state={r.state}>{status}</small>}
            </h2>
            <Drawing gap={gap} label={title + (gap ? " · 300 mm" : " · 0 mm")} />
            <div className={s.controls}>
              <button type="button" id={"check-" + kind} data-testid={"check-" + kind} disabled={busy}
                onClick={() => {
                  if (!checked) return run(kind);
                  const target = document.getElementById("check-" + other);
                  target?.focus({ preventScroll: true });
                  target?.closest("section")?.scrollIntoView({ block: "start", behavior: "instant" });
                }}>
                {r.state === "pending" ? t("검사 중…", "Checking…") :
                 r.state === "error" ? t("다시 요청", "Retry request") :
                 checked ? (gap ? t("벽을 이은 도면 보기", "View closed corner") : t("벽이 끊긴 도면 보기", "View open corner")) :
                 title + t(" 검사", " · Run check")} →
              </button>
              <div role="status" data-testid={"result-" + kind} className={s.result} data-state={r.state}>
                {r.state === "idle" && t("검사 전", "Ready to check")}
                {r.state === "pending" && t("첫 연결에는 1분 이상 걸릴 수 있습니다.", "The server may take over a minute to wake up.")}
                {r.state === "error" && <>
                  {t("검사 결과를 받지 못했습니다. 다시 시도해 주세요.", "No reliable result. Please retry shortly.")}{" "}
                  <a href={notebook}>{t("Colab에서 직접 검사", "Run the Python check in Colab")} ↗</a>
                </>}
                {r.state === "blocked" && <><strong>{t("외벽이 닫히지 않아 내보내기 차단", "Open perimeter · export blocked")}</strong><code>DG_ARCH_EXTERIOR_OPEN</code></>}
                {r.state === "passed" && <><strong>{t("검사 통과 · 면적", "Passed · area")} 96 m²</strong>
                  <a data-testid="sample-download" download="datumguard-96m2.zip" href={"data:application/zip;base64," + r.zip}>
                    {t("예제 DXF와 검사 결과 받기 (ZIP)", "Download sample DXF and report (ZIP)")}</a></>}
              </div>
            </div>
          </section>;
        })}
      </div>
      <div className={s.bottom}>
        <div>
          <h2>{t("직접 바꿔 볼까요?", "Try your own edit")}</h2>
          <p>{t("편집기에서 ‘300 mm open loop’를 선택하고 북쪽 벽의 끝점 X를 0으로 바꾼 뒤 검사해 보세요.",
            "Choose “300 mm open loop” in the editor, set the north wall’s end X to 0 and verify again.")}</p>
          <a href="/dxf-units.html">{t("내 DXF 단위 확인 · 업로드 없음", "Check my DXF units locally")} →</a>
          <a href="/dxf-units.html" download="DatumGuard-DXF-units.html">{t("오프라인 단위 검사기 저장", "Save the offline unit checker")} ↓</a>
          <Link href="/">{t("평면 편집기 열기", "Open floor plan editor")} →</Link>
          <a href={notebook}>{t("DXF · STEP · IFC 실습", "Run the DXF, STEP & IFC notebook")} ↗</a>
        </div>
        <div>
          <h2>{t("어떤 오류를 더 잡아야 할까요?", "What should we catch next?")}</h2>
          <p>{t("민감한 도면은 제외하고 겪은 문제를 알려주세요. 유용했다면 GitHub에서 Star로 저장할 수 있습니다.",
            "Tell us about a drawing error without sharing sensitive files. Star the repo if this helped.")}</p>
          <a href={repo + "/discussions"}>{t("의견 남기기", "Give feedback")} ↗</a>
          <a href={repo}>{t("☆ GitHub에서 저장", "☆ Star on GitHub")}</a>
        </div>
      </div>
      <footer>{t("도면 검증 예제입니다. 구조 안전이나 법규 적합성을 판정하지 않습니다.", "This example checks geometry only. It cannot certify safety or code compliance.")}　<Link href="/privacy">{t("개인정보 안내", "Privacy")}</Link></footer>
    </div>
  </main>;
}

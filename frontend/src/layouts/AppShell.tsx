import { Link, matchPath, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useContext, type KeyboardEvent } from "react";
import { ServiceSessionContext } from "../service/SessionProvider";

import brandDark from "../assets/navigation/brand.svg";
import brandLight from "../assets/navigation/brand-light.svg";
import collectionDark from "../assets/navigation/collection.svg";
import collectionLight from "../assets/navigation/collection-light.svg";
import eventsDark from "../assets/navigation/events.svg";
import eventsLight from "../assets/navigation/events-light.svg";
import keywordsDark from "../assets/navigation/keywords.svg";
import keywordsLight from "../assets/navigation/keywords-light.svg";
import overviewDark from "../assets/navigation/overview.svg";
import overviewLight from "../assets/navigation/overview-light.svg";
import projectDark from "../assets/navigation/project.svg";
import projectLight from "../assets/navigation/project-light.svg";
import reactionsDark from "../assets/navigation/reactions.svg";
import reactionsLight from "../assets/navigation/reactions-light.svg";
import searchDark from "../assets/navigation/search.svg";
import searchLight from "../assets/navigation/search-light.svg";
import settingsDark from "../assets/navigation/settings.svg";
import settingsLight from "../assets/navigation/settings-light.svg";
import steamDark from "../assets/navigation/steam.svg";
import steamLight from "../assets/navigation/steam-light.svg";
import youtubeDark from "../assets/navigation/youtube.svg";
import youtubeLight from "../assets/navigation/youtube-light.svg";
import { getRoute } from "../app/routeDefinitions";

type NavigationIconProps = {
  dark: string;
  light: string;
};

/**
 * 테마에 맞는 탐색 아이콘을 표시한다.
 * Dark/Light 이미지의 실제 노출 여부는 CSS에서 제어한다.
 */
function NavigationIcon({ dark, light }: NavigationIconProps) {
  return (
    <span aria-hidden="true" className="navigation-icon">
      <img className="icon-dark" src={dark} />
      <img className="icon-light" src={light} />
    </span>
  );
}

const groups = [
  {
    label: "관측",
    items: [
      { label: "대시보드", route: getRoute("YU-06"), dark: overviewDark, light: overviewLight },
      { label: "프로젝트", route: getRoute("YU-04"), dark: projectDark, light: projectLight },
    ],
  },
  {
    label: "플랫폼",
    items: [
      { label: "채널 연결", route: getRoute("YU-02"), dark: steamDark, light: steamLight },
      { label: "댓글 분석", route: getRoute("YU-07"), dark: youtubeDark, light: youtubeLight },
    ],
  },
  {
    label: "분석",
    items: [
      { label: "트렌드 관측", route: getRoute("YU-08"), dark: reactionsDark, light: reactionsLight },
      { label: "근거 검증", route: getRoute("YU-09"), dark: keywordsDark, light: keywordsLight },
      { label: "이슈 관리", route: getRoute("YU-11"), dark: eventsDark, light: eventsLight },
    ],
  },
];

const NAV_ALIASES: Record<string, string[]> = {
  "/admin": ["/admin/analytics"],
  "/admin/users": ["/admin/members"],
};

/**
 * 공통 사이드바의 메뉴 항목.
 * 같은 화면의 기존 경로도 현재 메뉴에 연결한다.
 */
function NavigationItem({
  label,
  href,
  dark,
  light,
}: {
  label: string;
  href: string;
  dark: string;
  light: string;
}) {
  const { pathname } = useLocation();
  const paths = [href, ...(NAV_ALIASES[href] ?? [])];
  const active = paths.some((path) => matchPath({ path, end: href === "/admin" }, pathname));
  return (
    <Link
      aria-current={active ? "page" : undefined}
      className={active ? "sidebar-link active" : "sidebar-link"}
      title={label}
      to={href}
    >
      <NavigationIcon dark={dark} light={light} />
      <span className="sidebar-label">{label}</span>
    </Link>
  );
}

/**
 * 로그인 페이지를 제외한 주요 내부 화면의 공통 레이아웃.
 *
 * 사이드바와 본문 영역을 구성하며,
 * 선택된 하위 페이지를 Outlet에 표시한다.
 *
 * 데이터 조회와 접근 권한 검증은 담당하지 않는다.
 */
export function AppShell({service=false,admin=false}:{service?:boolean;admin?:boolean}={}) {
  const navigate=useNavigate();
  const session=useContext(ServiceSessionContext);
  const showSettings = service && !admin && session?.identity?.kind !== "ADMIN";
  const navigation=admin?[{label:"운영",items:[{label:"이용 현황",route:{href:"/admin",code:"usage"},dark:overviewDark,light:overviewLight},{label:"회원 조회",route:{href:"/admin/users",code:"members"},dark:projectDark,light:projectLight}]}]:service?[{label:"관측",items:[{label:"대시보드",route:{href:"/dashboard",code:"dashboard"},dark:overviewDark,light:overviewLight},{label:"게임 탐색",route:{href:"/games",code:"games"},dark:projectDark,light:projectLight},{label:"태그 시장 분석",route:{href:"/market-insights",code:"market-insights"},dark:reactionsDark,light:reactionsLight},{label:"리뷰 인사이트",route:{href:"/review-insights",code:"review-insights"},dark:keywordsDark,light:keywordsLight}]},{label:"플랫폼",items:[{label:"Steam 차트",route:{href:"/charts/steam",code:"steam"},dark:steamDark,light:steamLight},{label:"YouTube 관측",route:{href:"/charts/youtube",code:"youtube"},dark:youtubeDark,light:youtubeLight}]}]:groups;
  const reportRoute = getRoute("YU-12");

  function search(event: KeyboardEvent<HTMLInputElement>) {
    if (!service || admin || event.key !== "Enter" || event.nativeEvent.isComposing
        || event.nativeEvent.keyCode === 229) return;
    event.preventDefault();
    navigate("/games?" + new URLSearchParams({ q: event.currentTarget.value, page: "0" }));
  }

  return (
    <div className={"app-shell"+(service?" service-shell":"")}>
      <a className="skip-link" href="#main-content">본문으로 건너뛰기</a>
      <aside className="app-sidebar" aria-label="YOUTOPIA 주 탐색">
        <Link className="sidebar-brand" to={admin ? "/admin" : service ? "/dashboard" : "/"} aria-label="YOUTOPIA 홈">
          <NavigationIcon dark={brandDark} light={brandLight} />
          <strong className="sidebar-brand-copy">YOUTOPIA</strong>
        </Link>

        <label className="sidebar-search">
          <span className="sr-only">게임 검색</span>
          <NavigationIcon dark={searchDark} light={searchLight} />
          <input disabled={!service||admin} placeholder="게임 검색" type="search" maxLength={200} onKeyDown={search} />
        </label>

        <nav className="sidebar-navigation">
          {navigation.map((group) => (
            <section className="sidebar-group" key={group.label}>
              <h2 className="sidebar-group-label">{group.label}</h2>
              {group.items.map((item) => (
                <NavigationItem
                  dark={item.dark}
                  href={item.route.href}
                  key={item.route.code}
                  label={item.label}
                  light={item.light}
                />
              ))}
            </section>
          ))}
        </nav>

        <div className="sidebar-operations">
          <span className="sidebar-group-label">운영</span>
          {service&&admin&&<NavigationItem dark={settingsDark} light={settingsLight} href="/admin/security" label="관리자 보안"/>}
          {service&&admin&&<NavigationItem dark={projectDark} light={projectLight} href="/games" label="공개 게임 목록"/>}
          {service&&!admin&&session?.status==="authenticated"&&session.identity?.kind==="ADMIN"&&<NavigationItem dark={settingsDark} light={settingsLight} href="/admin" label="관리자 화면"/>}
          {!service&&<NavigationItem
            dark={collectionDark}
            href={reportRoute.href}
            label="AI · 보고서"
            light={collectionLight}
          />}
          {showSettings && <NavigationItem dark={settingsDark} light={settingsLight} href="/settings" label="설정" />}
          {!service && <button aria-disabled="true" className="sidebar-link" disabled title="설정" type="button">
            <NavigationIcon dark={settingsDark} light={settingsLight} />
            <span className="sidebar-label">설정</span>
          </button>}
        </div>
      </aside>
      <main className="app-main" id="main-content" tabIndex={-1}>
        <Outlet />
      </main>
    </div>
  );
}

import { useEffect, useMemo, useState } from "react";
import { motion } from "framer-motion";
import Sidebar, { type Page } from "./components/Sidebar";
import TopBar from "./components/TopBar";
import Chat from "./pages/Chat";
import Settings from "./pages/Settings";
import Projects from "./pages/Projects";
import Tools from "./pages/Tools";
import { NavProvider } from "./lib/nav";
import { HealthProvider, useHealth } from "./lib/health";
import { MotionProvider, useMotion } from "./lib/motion";
import { pageEnter, welcomeEmberIntensity } from "./lib/pagemotion";
import LoadingScreen from "./components/LoadingScreen";
import EmberField from "./components/EmberField";
import { ChatProvider, useChat } from "./lib/chat";

const TITLES: Record<Exclude<Page, "chat">, string> = { projects: "Projects", tools: "Tools", settings: "Settings" };

function Shell() {
  const [page, setPage] = useState<Page>("chat");
  const [collapsed, setCollapsed] = useState(() => window.innerWidth < 900);
  const { conversations, activeId } = useChat();
  const { loading } = useHealth();
  const { effective } = useMotion();
  const enter = pageEnter(effective);
  const [focusTool, setFocusTool] = useState<string | null>(null);
  const [focusProject, setFocusProject] = useState<string | null>(null);
  const nav = useMemo(() => ({
    openTool: (n: string) => { setFocusTool(n); setPage("tools"); }, focusTool, clearToolFocus: () => setFocusTool(null),
    openProject: (n: string) => { setFocusProject(n); setPage("projects"); }, focusProject, clearProjectFocus: () => setFocusProject(null),
  }), [focusTool, focusProject]);

  // Collapse automatically on narrow windows.
  useEffect(() => {
    const mq = window.matchMedia("(max-width: 899px)");
    const on = (e: MediaQueryListEvent) => { if (e.matches) setCollapsed(true); };
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);

  const title = page === "chat" ? (conversations.find((c) => c.id === activeId)?.title ?? "Home") : TITLES[page];

  return (
    <NavProvider value={nav}>
    <LoadingScreen ready={!loading} />
    <div className="flex h-full bg-ground">
      <Sidebar page={page} onPage={setPage} collapsed={collapsed} onToggle={() => setCollapsed((c) => !c)} />
      <main className="flex min-w-0 flex-1 flex-col">
        <TopBar title={title} />
        <div className="relative min-h-0 flex-1">
          {/* One ember field for the whole chat area, mounted once and never keyed on the page or the conversation:
              switching between a new chat and an existing chat (or any page and back) pauses and resumes it, it never restarts. */}
          <EmberField active={page === "chat"} intensity={welcomeEmberIntensity(effective)}
            className={`pointer-events-none absolute inset-0 h-full w-full transition-opacity duration-300 ${page === "chat" ? "opacity-100" : "opacity-0"}`} />
          <div className="relative h-full overflow-y-auto">
            {/* No exit animation: the old page disappears at once and the new one eases in from a visible level, so nothing flashes. */}
            <motion.div key={page} className="h-full" initial={enter.initial} animate={{ opacity: 1, y: 0 }} transition={{ ...enter.transition, ease: "easeOut" }}>
              {page === "chat" && <Chat />}
              {page === "projects" && <Projects />}
              {page === "tools" && <Tools />}
              {page === "settings" && <Settings />}
            </motion.div>
          </div>
        </div>
      </main>
    </div>
    </NavProvider>
  );
}

export default function App() {
  return (
    <MotionProvider>
      <HealthProvider>
        <ChatProvider>
          <Shell />
        </ChatProvider>
      </HealthProvider>
    </MotionProvider>
  );
}

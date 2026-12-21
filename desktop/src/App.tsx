// Routes and app shell. Shared file, owned by track B (CONTRACT §1).
import { Bell, Inbox, Map, Settings2, Users } from "lucide-react";
import { HashRouter, NavLink, Navigate, Route, Routes } from "react-router-dom";
import { Banner } from "@/components/Banner";
import { AppStatusProvider, useAppStatus } from "@/hooks/useAppStatus";
import { cn } from "@/lib/utils";
import { he } from "@/strings.he";
import { AreasScreen } from "@/screens/AreasScreen";
import { ImportantScreen } from "@/screens/ImportantScreen";
import { InboxScreen } from "@/screens/InboxScreen";
import { PeopleScreen } from "@/screens/PeopleScreen";
import { RulesScreen } from "@/screens/RulesScreen";

function Nav() {
  const { status } = useAppStatus();
  const unhandled = status?.unhandled_important ?? 0;
  const items = [
    { to: "/inbox", label: he.nav.inbox, icon: Inbox },
    { to: "/important", label: he.nav.important, icon: Bell, count: unhandled },
    { to: "/people", label: he.nav.people, icon: Users },
    { to: "/areas", label: he.nav.areas, icon: Map },
    { to: "/rules", label: he.nav.rules, icon: Settings2 },
  ];
  return (
    <nav aria-label={he.appName} className="flex w-52 shrink-0 flex-col gap-1 border-e border-border bg-card p-3">
      <div className="mb-3 px-2 pt-1 text-lg font-bold" dir="ltr">
        {he.appName}
      </div>
      {items.map(({ to, label, icon: Icon, count }) => (
        <NavLink
          key={to}
          to={to}
          className={({ isActive }) =>
            cn(
              "flex items-center gap-3 rounded-md border-s-[3px] px-3 py-2.5 text-sm font-semibold transition-colors duration-150 hover:bg-muted",
              // Active item: teal accent bar on the start edge (logical, so right in RTL) and teal icon.
              isActive ? "border-primary bg-muted text-foreground [&_svg]:text-primary" : "border-transparent text-muted-foreground",
            )
          }
        >
          <Icon className="size-4 shrink-0" aria-hidden />
          <span>{label}</span>
          {!!count && (
            <span className="ms-auto rounded-full bg-destructive px-2 py-0.5 text-xs text-destructive-foreground tabular-nums">{count}</span>
          )}
        </NavLink>
      ))}
    </nav>
  );
}

function Shell() {
  return (
    <div className="flex h-full">
      <Nav />
      <main className="flex min-w-0 flex-1 flex-col">
        <Banner />
        <div className="min-h-0 flex-1">
          <Routes>
            <Route path="/" element={<Navigate to="/inbox" replace />} />
            <Route path="/inbox" element={<InboxScreen />} />
            <Route path="/important" element={<ImportantScreen />} />
            <Route path="/people" element={<PeopleScreen />} />
            <Route path="/areas" element={<AreasScreen />} />
            <Route path="/rules" element={<RulesScreen />} />
            <Route path="*" element={<Navigate to="/inbox" replace />} />
          </Routes>
        </div>
      </main>
    </div>
  );
}

export default function App() {
  return (
    <AppStatusProvider>
      <HashRouter>
        <Shell />
      </HashRouter>
    </AppStatusProvider>
  );
}

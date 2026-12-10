import { SIDEBAR_COLLAPSED_KEY } from "@/config/sidebar";

/**
 * Runs before first paint (like ThemeScript) so a collapsed rail is not drawn
 * expanded first: it sets `data-sidebar="collapsed"` on <html>, and
 * globals.css narrows the sidebar until AppShell marks the shell ready.
 * There is no CSP in next.config/middleware, so no nonce is needed.
 */
export function sidebarBlockingScript(key = SIDEBAR_COLLAPSED_KEY): string {
  return `(function(){try{if(localStorage.getItem(${JSON.stringify(key)})==="1"){document.documentElement.dataset.sidebar="collapsed";}}catch(e){}})();`;
}

export function SidebarScript() {
  return (
    <script dangerouslySetInnerHTML={{ __html: sidebarBlockingScript() }} />
  );
}

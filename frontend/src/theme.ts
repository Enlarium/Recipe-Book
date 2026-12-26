// Sets the colour theme before the page first draws, so it never flashes the wrong one.
// Built as a file of its own and loaded as a plain blocking script in <head> (the
// Content-Security-Policy forbids inline ones), so it can't import anything. The
// toggle in the top bar, and later changes of the system setting: header.ts.
{
  let saved: string | null = null;
  try {
    saved = localStorage.getItem("theme"); // the same key as in header.ts
  } catch {
    // Storage is blocked: follow the system setting.
  }
  document.documentElement.dataset.theme = saved === "light" || saved === "dark" ? saved
    : matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

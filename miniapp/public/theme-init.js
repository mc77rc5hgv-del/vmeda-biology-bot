try {
  const saved = localStorage.getItem("vmeda:theme:v1");
  const theme = saved === "dark" || saved === "light" ? saved
    : saved === "auto" && matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  document.documentElement.dataset.theme = theme;
  document.documentElement.style.colorScheme = theme;
} catch { /* Keep light when storage is unavailable. */ }

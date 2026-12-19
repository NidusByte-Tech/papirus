// Applied before first paint so the window never flashes the wrong theme.
(function () {
  try {
    var choice = localStorage.getItem("pav-theme");
    if (choice === "light" || choice === "dark") document.documentElement.dataset.theme = choice;
  } catch (_error) {
    /* storage unavailable: follow the system theme */
  }
})();

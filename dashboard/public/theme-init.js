(function () {
  try {
    var t = localStorage.getItem("theme");
    var d = t ? t === "dark" : true;
    if (d) document.documentElement.classList.add("dark");
  } catch (e) {}
})();

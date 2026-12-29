(() => {
    const stage = document.getElementById("presentation");
    const slides = Array.from(stage.children);
    const controls = document.getElementById("controls");
    const previous = document.getElementById("previous");
    const next = document.getElementById("next");
    const position = document.getElementById("position");
    const fullscreen = document.getElementById("fullscreen");
    let current = 0;

    function show(index) {
        current = Math.max(0, Math.min(index, slides.length - 1));
        slides.forEach((slide, i) => { slide.hidden = i !== current; });
        position.value = `${current + 1} / ${slides.length}`;
        previous.disabled = current === 0;
        next.disabled = current === slides.length - 1;
    }

    previous.addEventListener("click", () => show(current - 1));
    next.addEventListener("click", () => show(current + 1));
    fullscreen.hidden = !document.fullscreenEnabled;
    fullscreen.addEventListener("click", () => {
        const action = document.fullscreenElement
            ? document.exitFullscreen() : document.documentElement.requestFullscreen();
        action.catch(() => {});
    });

    document.addEventListener("keydown", event => {
        if (event.altKey || event.ctrlKey || event.metaKey ||
            event.target.closest?.("input, select, textarea, [contenteditable]")) return;
        const key = event.key;
        if (key === "ArrowLeft" || key === "PageUp") show(current - 1);
        else if (key === "ArrowRight" || key === "PageDown") show(current + 1);
        else if (key === "Home") show(0);
        else if (key === "End") show(slides.length - 1);
        else if (key === " " && !event.target.closest?.("button, a")) show(current + (event.shiftKey ? -1 : 1));
        else return;
        event.preventDefault();
    });

    show(0);
    document.body.classList.add("playing");
    controls.hidden = false;
})();

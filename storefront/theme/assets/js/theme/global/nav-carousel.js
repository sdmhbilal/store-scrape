/*
 * Slide the top menu sideways when its items do not fit on one row.
 * @param {Menu} menu - its open dropdown is closed when the row slides
 */
export default function navCarousel(menu) {
    const row = document.querySelector('[data-nav-carousel]');
    const previous = document.querySelector('[data-nav-carousel-arrow="previous"]');
    const next = document.querySelector('[data-nav-carousel-arrow="next"]');

    if (!row || !previous || !next) return;

    const update = () => {
        // One pixel of slack, because browsers round scroll positions.
        previous.disabled = row.scrollLeft <= 1;
        next.disabled = row.scrollLeft + row.clientWidth >= row.scrollWidth - 1;
    };

    const slide = direction => {
        menu.collapseAll();
        row.scrollBy({ left: direction * row.clientWidth * 0.8 });
    };

    previous.addEventListener('click', () => slide(-1));
    next.addEventListener('click', () => slide(1));
    row.addEventListener('scroll', update, { passive: true });
    window.addEventListener('resize', update);

    // On a department's own page, start with that department in view.
    const active = row.querySelector(':scope > .navPages-item > .activePage');
    if (active) {
        const item = active.getBoundingClientRect();
        const view = row.getBoundingClientRect();
        if (item.right > view.right) row.scrollBy({ left: item.left - view.left, behavior: 'instant' });
    }

    update();
    if (document.fonts) document.fonts.ready.then(update);
}

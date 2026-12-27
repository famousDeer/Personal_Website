(() => {
    const canvas = document.querySelector('[data-measure-chart]');
    const series = JSON.parse(document.getElementById('measure-points').textContent);
    const links = document.querySelectorAll('[data-metric]');
    const summaries = document.querySelectorAll('[data-summary]');
    const date = new Intl.DateTimeFormat('pl-PL', { dateStyle: 'short', timeZone: 'UTC' });
    let selected = document.querySelector('[data-metric][aria-current]');

    const chart = AppCharts.slot(() => {
        const name = selected.dataset.metric;
        const points = series[name].map(point => ({ x: Date.parse(point.day), y: point.value }));
        canvas.parentElement.hidden = points.length < 2;
        if (points.length < 2) { return null; }

        const summary = document.querySelector('[data-summary="' + name + '"]');
        canvas.setAttribute('aria-label', summary.querySelector('h2').textContent + '. Dane w historii pomiarów.');
        const label = value => value.toLocaleString('pl-PL') + ' ' + summary.dataset.unit;
        const options = AppCharts.baseOptions();
        options.animation = false;
        options.plugins.legend.display = false;
        options.plugins.tooltip.callbacks = {
            title: items => date.format(items[0].parsed.x),
            label: item => label(item.parsed.y),
        };
        // Zachowaj rzeczywiste odstępy między pomiarami.
        Object.assign(options.scales.x, {
            type: 'linear',
            min: points[0].x,
            max: points[points.length - 1].x,
            afterBuildTicks: axis => { axis.ticks = points.map(point => ({ value: point.x })); },
        });
        options.scales.x.ticks.callback = value => date.format(value);
        options.scales.y.ticks.callback = label;
        const color = AppCharts.palette().categories[0];
        return new Chart(canvas, {
            type: 'line', options,
            data: { datasets: [{ data: points, borderColor: color, backgroundColor: color, borderWidth: 2 }] },
        });
    });

    function select(link) {
        selected.removeAttribute('aria-current');
        selected = link;
        selected.setAttribute('aria-current', 'true');
        const name = selected.dataset.metric;
        summaries.forEach(summary => { summary.hidden = summary.dataset.summary !== name; });
        document.querySelectorAll('[data-part]').forEach(part => {
            part.classList.toggle('is-selected', part.dataset.part === name);
        });
        chart.redraw();
    }

    links.forEach(link => link.addEventListener('click', event => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button !== 0) { return; }
        event.preventDefault();
        if (selected === link) { return; }
        select(link);
        const url = new URL(location.href);
        url.searchParams.set('metric', link.dataset.metric);
        url.hash = '';
        history.replaceState(null, '', url);
    }));
    select(selected);
})();

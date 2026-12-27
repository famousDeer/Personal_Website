(() => {
    const canvas = document.querySelector('[data-measure-chart]');
    const unit = canvas.dataset.unit;
    const points = JSON.parse(document.getElementById('measure-points').textContent)
        .map(point => ({ x: Date.parse(point.day), y: point.value }));
    const date = new Intl.DateTimeFormat('pl-PL', { dateStyle: 'short', timeZone: 'UTC' });
    const label = value => value.toLocaleString('pl-PL') + ' ' + unit;

    AppCharts.register(() => {
        const options = AppCharts.baseOptions();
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
})();

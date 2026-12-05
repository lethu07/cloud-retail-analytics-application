'use strict';
(() => {
    const table = document.getElementById('household-risk-table');
    if (!table) return;
    const body = table.tBodies[0];
    const search = document.getElementById('risk-table-search');
    const status = document.getElementById('risk-table-status');
    const rows = Array.from(body.rows);
    search.addEventListener('input', () => {
        const query = search.value.toLocaleLowerCase().trim();
        rows.forEach(row => { row.hidden = !row.textContent.toLocaleLowerCase().includes(query); });
        status.textContent = rows.filter(row => !row.hidden).length + ' of ' + rows.length + ' households shown in table; cards and charts are unchanged.';
    });
    table.querySelectorAll('thead .sort-button').forEach((button, index) => {
        button.addEventListener('click', () => {
            const heading = button.closest('th');
            const ascending = heading.getAttribute('aria-sort') !== 'ascending';
            table.querySelectorAll('thead th').forEach(th => th.setAttribute('aria-sort', 'none'));
            heading.setAttribute('aria-sort', ascending ? 'ascending' : 'descending');
            rows.sort((a, b) => {
                const x = a.cells[index].dataset.sort || '';
                const y = b.cells[index].dataset.sort || '';
                if (!x || !y) return x ? -1 : y ? 1 : 0; // Undefined values always last.
                let comparison;
                if (button.dataset.kind === 'id') comparison = BigInt(x) < BigInt(y) ? -1 : BigInt(x) > BigInt(y) ? 1 : 0;
                else if (button.dataset.kind === 'number') comparison = Number(x) - Number(y);
                else comparison = x.localeCompare(y);
                return ascending ? comparison : -comparison;
            });
            rows.forEach(row => body.appendChild(row));
        });
    });
})();

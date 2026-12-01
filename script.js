/* =============================================
   StockVista Analysis Platform — Interactive JavaScript
   ============================================= */

document.addEventListener('DOMContentLoaded', () => {

    // ===== TICKER DATA =====
    // Quotes are filled only from the backend; no sample prices are shown.
    const tickerData = [];

    const formatTickerChange = (pct) => {
        const value = Number(pct);
        if (!Number.isFinite(value)) return '';
        return `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;
    };

    function initTicker() {
        const track = document.getElementById('tickerTrack');
        if (!track) return;

        const renderTrack = () => {
            if (!tickerData.length) {
                track.innerHTML = '<div class="ticker-item"><span class="ticker-item__name">Market feed</span><span>Live quotes unavailable</span></div>';
                return;
            }
            const itemsHTML = tickerData.map(item => `
                <div class="ticker-item">
                    <span class="ticker-item__name">${item.name}</span>
                    <span>${item.value}</span>
                    <span class="ticker-item__change ${item.positive ? 'positive' : 'negative'}">${item.change}</span>
                </div>
            `).join('');
            track.innerHTML = itemsHTML + itemsHTML;
        };

        renderTrack();

        if (window.apiClient) {
            Promise.all([
                window.apiClient.getIndices(),
                window.apiClient.getQuote('BTCUSDT'),
                window.apiClient.getQuote('ETHUSDT'),
                window.apiClient.getCurrenciesCatalog()
            ]).then(([indices, btc, eth, currencies]) => {
                tickerData.length = 0;
                (Array.isArray(indices) ? indices : []).forEach(idx => {
                    const value = Number(idx && idx.value);
                    if (!idx || !Number.isFinite(value)) return;
                    const pct = Number(idx.change_pct);
                    tickerData.push({
                        name: idx.name || 'Index',
                        value: value.toLocaleString('en-IN', { maximumFractionDigits: 2 }),
                        change: formatTickerChange(pct),
                        positive: Number.isFinite(pct) ? pct >= 0 : true
                    });
                });
                [['BTC/USD', btc], ['ETH/USD', eth]].forEach(([name, quote]) => {
                    const price = Number(quote && quote.price);
                    if (!Number.isFinite(price) || price <= 0) return;
                    const pct = Number(quote.change_pct);
                    tickerData.push({
                        name,
                        value: '$' + price.toLocaleString('en-IN', { maximumFractionDigits: 2 }),
                        change: formatTickerChange(pct),
                        positive: Number.isFinite(pct) ? pct >= 0 : true
                    });
                });
                const usdInr = Array.isArray(currencies)
                    ? currencies.find(c => c && c.symbol === 'USDINR')
                    : null;
                const fxPrice = Number(usdInr && usdInr.price);
                if (usdInr && Number.isFinite(fxPrice) && fxPrice > 0) {
                    const fxPct = Number(usdInr.change_pct);
                    tickerData.push({
                        name: 'USD/INR',
                        value: fxPrice.toFixed(2),
                        change: formatTickerChange(fxPct),
                        positive: Number.isFinite(fxPct) ? fxPct >= 0 : true
                    });
                }
                renderTrack();
            }).catch(() => {
                tickerData.length = 0;
                renderTrack();
            });

            const tickerSymbolMap = { 'BTCUSDT': 'BTC/USD', 'ETHUSDT': 'ETH/USD', 'USDINR': 'USD/INR' };
            window.apiClient.onTick((ticks) => {
                if (!Array.isArray(ticks) || !tickerData.length) return;
                let changed = false;
                ticks.forEach(t => {
                    if (!t || t.is_synthetic) return;
                    const price = Number(t.price);
                    if (!Number.isFinite(price) || price <= 0) return;
                    const mappedName = tickerSymbolMap[t.symbol] || t.symbol;
                    const item = tickerData.find(x => x.name === mappedName);
                    if (!item) return;
                    const pct = Number(t.change_pct);
                    item.value = (mappedName.includes('USD') && !mappedName.includes('/INR'))
                        ? '$' + price.toLocaleString('en-IN', { maximumFractionDigits: 2 })
                        : mappedName === 'USD/INR'
                            ? price.toFixed(2)
                            : price.toLocaleString('en-IN', { maximumFractionDigits: 2 });
                    item.change = formatTickerChange(pct);
                    item.positive = Number.isFinite(pct) ? pct >= 0 : item.positive;
                    changed = true;
                });
                if (!changed) return;
                track.querySelectorAll('.ticker-item').forEach(node => {
                    const name = node.querySelector('.ticker-item__name')?.textContent;
                    const item = tickerData.find(x => x.name === name);
                    if (!item) return;
                    const spans = node.querySelectorAll('span');
                    if (spans[1]) spans[1].textContent = item.value;
                    if (spans[2]) {
                        spans[2].textContent = item.change;
                        spans[2].className = 'ticker-item__change ' + (item.positive ? 'positive' : 'negative');
                    }
                });
            });
        }
    }

    // ===== NAVBAR SCROLL EFFECT =====
    function initNavbarScroll() {
        const navbar = document.getElementById('navbar');
        let lastScroll = 0;

        window.addEventListener('scroll', () => {
            const currentScroll = window.scrollY;
            navbar.classList.toggle('scrolled', currentScroll > 50);
            lastScroll = currentScroll;
        });
    }

    // ===== MOBILE NAV =====
    function initMobileNav() {
        const hamburger = document.getElementById('navHamburger');
        const navMenu = document.getElementById('navMenu');

        hamburger.addEventListener('click', () => {
            navMenu.classList.toggle('open');
            hamburger.classList.toggle('active');
        });

        // Close on link click
        navMenu.querySelectorAll('.navbar__link').forEach(link => {
            link.addEventListener('click', () => {
                navMenu.classList.remove('open');
                hamburger.classList.remove('active');
            });
        });
    }

    // ===== MINI CHARTS (Canvas sparklines) =====
    function drawSparkline(canvasId, data, color, fillColor) {
        const canvas = document.getElementById(canvasId);
        if (!canvas) return;
        const ctx = canvas.getContext('2d');
        const dpr = window.devicePixelRatio || 1;

        canvas.width = canvas.offsetWidth * dpr;
        canvas.height = canvas.offsetHeight * dpr;
        ctx.scale(dpr, dpr);

        const w = canvas.offsetWidth;
        const h = canvas.offsetHeight;
        const padding = 2;
        const min = Math.min(...data);
        const max = Math.max(...data);
        const range = max - min || 1;

        ctx.clearRect(0, 0, w, h);

        // Fill gradient
        const grad = ctx.createLinearGradient(0, 0, 0, h);
        grad.addColorStop(0, fillColor);
        grad.addColorStop(1, 'transparent');

        ctx.beginPath();
        ctx.moveTo(padding, h);
        data.forEach((val, i) => {
            const x = padding + (i / (data.length - 1)) * (w - padding * 2);
            const y = h - padding - ((val - min) / range) * (h - padding * 2);
            if (i === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
        });
        // Close path for fill
        ctx.lineTo(w - padding, h);
        ctx.lineTo(padding, h);
        ctx.closePath();
        ctx.fillStyle = grad;
        ctx.fill();

        // Line
        ctx.beginPath();
        data.forEach((val, i) => {
            const x = padding + (i / (data.length - 1)) * (w - padding * 2);
            const y = h - padding - ((val - min) / range) * (h - padding * 2);
            if (i === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
        });
        ctx.strokeStyle = color;
        ctx.lineWidth = 2;
        ctx.lineJoin = 'round';
        ctx.lineCap = 'round';
        ctx.stroke();
    }

    function initHeroCharts() {
        if (window.apiClient) {
            Promise.all([
                window.apiClient.getCandles('NIFTY 50', '1d', 30),
                window.apiClient.getCandles('SENSEX', '1d', 30),
                window.apiClient.getCandles('BANK NIFTY', '1d', 30),
                window.apiClient.getIndices()
            ]).then(([niftyCandles, sensexCandles, bankCandles, indices]) => {
                // Update Index Values and Changes
                if (indices && indices.length > 0) {
                    const n = indices.find(x => x.name.includes('NIFTY 50'));
                    if (n) {
                        const valEl = document.getElementById('heroNiftyVal');
                        const chgEl = document.getElementById('heroNiftyChange');
                        if (valEl) valEl.textContent = n.value.toLocaleString('en-IN');
                        if (chgEl) {
                            chgEl.textContent = (n.change_pct > 0 ? '+' : '') + n.change_pct + '%';
                            chgEl.className = 'hero__mini-chart-change ' + (n.positive ? 'positive' : 'negative');
                        }
                    }
                    const s = indices.find(x => x.name.includes('SENSEX'));
                    if (s) {
                        const valEl = document.getElementById('heroSensexVal');
                        const chgEl = document.getElementById('heroSensexChange');
                        if (valEl) valEl.textContent = s.value.toLocaleString('en-IN');
                        if (chgEl) {
                            chgEl.textContent = (s.change_pct > 0 ? '+' : '') + s.change_pct + '%';
                            chgEl.className = 'hero__mini-chart-change ' + (s.positive ? 'positive' : 'negative');
                        }
                    }
                    const b = indices.find(x => x.name.includes('BANK NIFTY'));
                    if (b) {
                        const valEl = document.getElementById('heroBankNiftyVal');
                        const chgEl = document.getElementById('heroBankNiftyChange');
                        if (valEl) valEl.textContent = b.value.toLocaleString('en-IN');
                        if (chgEl) {
                            chgEl.textContent = (b.change_pct > 0 ? '+' : '') + b.change_pct + '%';
                            chgEl.className = 'hero__mini-chart-change ' + (b.positive ? 'positive' : 'negative');
                        }
                    }
                }

                // Draw sparklines only from verified candle history.
                const drawHistory = (canvasId, candles) => {
                    const data = (Array.isArray(candles) ? candles : [])
                        .map(c => Number(c && c.close))
                        .filter(Number.isFinite);
                    if (data.length < 2) return;
                    const positive = data[data.length - 1] >= data[0];
                    drawSparkline(canvasId, data, positive ? '#00d09c' : '#ff5252',
                        positive ? 'rgba(0, 208, 156, 0.1)' : 'rgba(255, 82, 82, 0.1)');
                };
                drawHistory('heroChartNifty', niftyCandles);
                drawHistory('heroChartSensex', sensexCandles);
                drawHistory('heroChartBankNifty', bankCandles);
            }).catch(() => {});
        }
    }

    // ===== MARKET INDICES =====
    async function renderIndices(tab) {
        const grid = document.getElementById('indicesGrid');
        if (!grid) return;
        grid.innerHTML = `<div style="padding:28px; text-align:center; color:var(--c-text-tertiary); font-size:13px;">Loading verified market data…</div>`;

        let data = [];
        if (window.apiClient) {
            try {
                if (tab === 'crypto') {
                    const symbols = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT'];
                    const quotes = await Promise.all(symbols.map(s => window.apiClient.getQuote(s)));
                    data = quotes.filter(Boolean).map(q => ({
                        name: q.symbol.replace('USDT', '/USDT'),
                        value: q.price.toLocaleString('en-IN', { maximumFractionDigits: 2 }),
                        change: `${q.change >= 0 ? '+' : ''}${q.change.toLocaleString('en-IN', { maximumFractionDigits: 2 })}`,
                        pct: `${q.change_pct >= 0 ? '+' : ''}${q.change_pct.toFixed(2)}%`,
                        positive: q.change >= 0,
                        sparkline: [q.price, q.price]
                    }));
                } else {
                    // Indian and global indices share the same IndexOverview shape.
                    const indices = tab === 'global'
                        ? await window.apiClient.getGlobalIndices()
                        : await window.apiClient.getIndices();
                    data = (indices || []).map(idx => ({
                        name: idx.name,
                        value: idx.value.toLocaleString('en-IN', { maximumFractionDigits: 2 }),
                        change: `${idx.change >= 0 ? '+' : ''}${idx.change.toLocaleString('en-IN', { maximumFractionDigits: 2 })}`,
                        pct: `${idx.change_pct >= 0 ? '+' : ''}${idx.change_pct.toFixed(2)}%`,
                        positive: idx.positive,
                        sparkline: idx.sparkline && idx.sparkline.length > 1 ? idx.sparkline : [idx.value, idx.value]
                    }));
                }
            } catch (e) {
                grid.innerHTML = `<div style="padding:28px; text-align:center; color:var(--c-text-tertiary); font-size:13px;">Live index data temporarily unavailable.</div>`;
                return;
            }
        }

        if (!data.length) {
            grid.innerHTML = `<div style="padding:28px; text-align:center; color:var(--c-text-tertiary); font-size:13px;">No verified index data available.</div>`;
            return;
        }

        grid.innerHTML = data.map(item => {
            const safeName = String(item.name).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
            return `
                <div class="index-card reveal">
                    <div class="index-card__header">
                        <span class="index-card__name">${safeName}</span>
                        <span class="index-card__badge ${item.positive ? 'positive' : 'negative'}">${item.pct}</span>
                    </div>
                    <div class="index-card__value">${item.value}</div>
                    <div class="index-card__change ${item.positive ? 'positive' : 'negative'}">${item.change} (${item.pct})</div>
                    <canvas class="index-card__chart" id="indexChart_${tab}_${data.indexOf(item)}"></canvas>
                </div>
            `;
        }).join('');

        requestAnimationFrame(() => {
            data.forEach((item, i) => {
                const spark = item.sparkline && item.sparkline.length > 1 ? item.sparkline : [item.value, item.value];
                const color = item.positive ? '#00d09c' : '#ff5252';
                drawSparkline(`indexChart_${tab}_${i}`, spark, color, 'transparent');
            });
            setTimeout(() => grid.querySelectorAll('.reveal').forEach(el => el.classList.add('visible')), 50);
        });
    }

    function initMarketTabs() {
        const tabContainer = document.getElementById('marketTabs');
        if (!tabContainer) return;
        tabContainer.addEventListener('click', (e) => {
            if (!e.target.classList.contains('tab')) return;
            tabContainer.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
            e.target.classList.add('active');
            renderIndices(e.target.dataset.tab);
        });

        renderIndices('indian');
    }

    // ===== TRENDING STOCKS TABLE =====
    let cachedTrending = null;

    function renderStocksTable(tab) {
        const tbody = document.getElementById('stocksTableBody');
        if (!tbody) return;

        function displayRows(list) {
            tbody.innerHTML = list.map((stock, i) => {
                const canvasId = `sparkline_${tab}_${i}`;
                const sym = stock.symbol;
                const comp = stock.name || stock.company || sym;
                const ltp = stock.price || stock.ltp || 0;
                const chg = stock.change || 0;
                const pct = stock.change_pct !== undefined ? stock.change_pct : (stock.pct || 0);
                const isPos = chg >= 0;
                const vol = typeof stock.volume === 'number' ? stock.volume.toLocaleString('en-IN') : (stock.volume || '—');
                const curr = sym.includes('USDT') ? '$' : '₹';
                const cat = sym.includes('USDT') ? 'crypto' : 'stocks';
                const encSym = encodeURIComponent(sym);

                return `
                    <tr onclick="location.href='predictions.html?symbol=${encSym}'" style="cursor:pointer;" title="View forecast for ${sym}">
                        <td>
                            <div class="stock-name">
                                <span class="stock-name__symbol">${sym}</span>
                                <span class="stock-name__company">${comp}</span>
                            </div>
                        </td>
                        <td><span class="stock-ltp">${curr}${ltp.toLocaleString('en-IN', { minimumFractionDigits: 2 })}</span></td>
                        <td><span class="stock-change ${isPos ? 'positive' : 'negative'}">${isPos ? '+' : ''}${typeof chg === 'number' ? chg.toFixed(2) : chg}</span></td>
                        <td><span class="stock-change ${isPos ? 'positive' : 'negative'}">${isPos ? '+' : ''}${typeof pct === 'number' ? pct.toFixed(2) : pct}%</span></td>
                        <td><span class="stock-volume">${vol}</span></td>
                        <td><canvas class="stock-sparkline" id="${canvasId}"></canvas></td>
                        <td><button class="stock-analyze-btn" onclick="event.stopPropagation(); location.href='analysis.html?cat=${cat}&symbol=${encSym}'">Analyze</button></td>
                    </tr>
                `;
            }).join('');

            requestAnimationFrame(() => {
                list.forEach((stock, i) => {
                    const canvasId = `sparkline_${tab}_${i}`;
                    const isPos = (stock.change >= 0) || (stock.change_pct >= 0);
                    const chartData = Array.isArray(stock.sparkline) ? stock.sparkline : [];
                    if (chartData.length < 2) return;
                    const color = isPos ? '#00d09c' : '#ff5252';
                    drawSparkline(canvasId, chartData, color, 'transparent');
                });
            });
        }

        if (window.apiClient) {
            if (cachedTrending) {
                const mapTab = { gainers: 'gainers', losers: 'losers', active: 'most_active' };
                const list = cachedTrending[mapTab[tab] || 'gainers'];
                if (list && list.length > 0) {
                    displayRows(list);
                    return;
                }
            }
            showMessage('Loading…');
            window.apiClient.getTrending().then(data => {
                if (data) cachedTrending = data;
                const mapTab = { gainers: 'gainers', losers: 'losers', active: 'most_active' };
                const list = data && data[mapTab[tab] || 'gainers'];
                if (list && list.length > 0) displayRows(list);
                else showMessage('Data unavailable right now');
            }).catch(() => showMessage('Data unavailable right now'));
        }

        function showMessage(text) {
            tbody.innerHTML = `<tr><td colspan="7" style="text-align:center; padding:24px; color:var(--c-text-tertiary);">${text}</td></tr>`;
        }
    }

    function initTrendingTabs() {
        const tabContainer = document.getElementById('trendingTabs');
        if (!tabContainer) return;
        tabContainer.addEventListener('click', (e) => {
            if (!e.target.classList.contains('tab')) return;
            tabContainer.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
            e.target.classList.add('active');
            renderStocksTable(e.target.dataset.tab);
        });

        renderStocksTable('gainers');
    }

    // ===== LSTM ESTIMATE DEMO CHART (Real Candle Data) =====
    function initPredictionChart() {
        const canvas = document.getElementById('predictionCanvas');
        if (!canvas) return;
        const ctx = canvas.getContext('2d');
        const dpr = window.devicePixelRatio || 1;

        canvas.width = canvas.offsetWidth * dpr;
        canvas.height = canvas.offsetHeight * dpr;
        ctx.scale(dpr, dpr);

        const w = canvas.offsetWidth;
        const h = canvas.offsetHeight;
        const pad = 8;

        const sym = String(window.currentSymbol || 'RELIANCE').toUpperCase();

        function renderChartLines(actualData, predictedData) {
            ctx.clearRect(0, 0, w, h);
            const allData = [...actualData, ...predictedData.slice(1)];
            const min = Math.min(...allData) * 0.99;
            const max = Math.max(...allData) * 1.01;
            const range = max - min || 1;

            function getX(i, total) { return pad + (i / (total - 1)) * (w - pad * 2); }
            function getY(val) { return h - pad - ((val - min) / range) * (h - pad * 2); }

            // Draw actual line
            ctx.beginPath();
            actualData.forEach((v, i) => {
                const x = getX(i, allData.length);
                const y = getY(v);
                if (i === 0) ctx.moveTo(x, y);
                else ctx.lineTo(x, y);
            });
            ctx.strokeStyle = '#4a9eff';
            ctx.lineWidth = 2.5;
            ctx.lineJoin = 'round';
            ctx.lineCap = 'round';
            ctx.stroke();

            // Draw predicted line (dashed)
            ctx.beginPath();
            const startIdx = actualData.length - 1;
            predictedData.forEach((v, i) => {
                const x = getX(startIdx + i, allData.length);
                const y = getY(v);
                if (i === 0) ctx.moveTo(x, y);
                else ctx.lineTo(x, y);
            });
            ctx.strokeStyle = '#00d09c';
            ctx.lineWidth = 2.5;
            ctx.setLineDash([6, 4]);
            ctx.stroke();
            ctx.setLineDash([]);

            // Divider
            const divX = getX(actualData.length - 1, allData.length);
            ctx.beginPath();
            ctx.moveTo(divX, pad);
            ctx.lineTo(divX, h - pad);
            ctx.strokeStyle = 'rgba(255, 255, 255, 0.15)';
            ctx.lineWidth = 1;
            ctx.setLineDash([3, 3]);
            ctx.stroke();
            ctx.setLineDash([]);

            // Endpoint dots
            const lastActual = actualData[actualData.length - 1];
            ctx.beginPath();
            ctx.arc(divX, getY(lastActual), 4, 0, Math.PI * 2);
            ctx.fillStyle = '#4a9eff';
            ctx.fill();

            const lastPred = predictedData[predictedData.length - 1];
            const predX = getX(allData.length - 1, allData.length);
            ctx.beginPath();
            ctx.arc(predX, getY(lastPred), 4, 0, Math.PI * 2);
            ctx.fillStyle = '#00d09c';
            ctx.fill();

            ctx.beginPath();
            ctx.arc(predX, getY(lastPred), 8, 0, Math.PI * 2);
            ctx.fillStyle = 'rgba(0, 208, 156, 0.2)';
            ctx.fill();
        }

        if (window.apiClient) {
            // A failed estimate must not prevent verified candles from being drawn.
            Promise.allSettled([
                window.apiClient.getCandles(sym, '1d', 20),
                window.apiClient.getEstimate(sym, 7)
            ]).then(([candlesResult, predResult]) => {
                const candles = candlesResult.status === 'fulfilled' ? candlesResult.value : null;
                const pred = predResult.status === 'fulfilled' ? predResult.value : null;
                if (candles && candles.length > 0) {
                    const actualData = candles.map(c => c.close);
                    let predictedData = [actualData[actualData.length - 1]];
                    const pts = pred && (pred.forecast_points || pred.predictions);
                    if (pts && pts.length > 0) {
                        predictedData = [actualData[actualData.length - 1], ...pts.map(p => p.predicted)];
                    }
                    renderChartLines(actualData, predictedData);
                }
            });
        }
    }

    // ===== COUNTER ANIMATION =====
    function animateCounters() {
        const counters = document.querySelectorAll('.hero__stat-number');
        counters.forEach(counter => {
            const target = parseInt(counter.dataset.target, 10);
            if (!Number.isFinite(target)) return;
            const duration = 2000;
            const start = performance.now();

            function updateCounter(now) {
                const elapsed = now - start;
                const progress = Math.min(elapsed / duration, 1);
                const eased = 1 - Math.pow(1 - progress, 3);
                counter.textContent = Math.floor(target * eased).toLocaleString();

                if (progress < 1) {
                    requestAnimationFrame(updateCounter);
                }
            }

            requestAnimationFrame(updateCounter);
        });
    }

    // ===== SCROLL REVEAL =====
    function initScrollReveal() {
        const observer = new IntersectionObserver((entries) => {
            entries.forEach(entry => {
                if (entry.isIntersecting) {
                    entry.target.classList.add('visible');
                }
            });
        }, { threshold: 0.1, rootMargin: '0px 0px -40px 0px' });

        document.querySelectorAll('.category-card, .feature-card, .course-card, .cta-card').forEach(el => {
            el.classList.add('reveal');
            observer.observe(el);
        });
    }

    // ===== CATEGORY CARD MOUSE GLOW =====
    function initCardGlow() {
        document.querySelectorAll('.category-card').forEach(card => {
            card.addEventListener('mousemove', (e) => {
                const rect = card.getBoundingClientRect();
                card.style.setProperty('--mouse-x', `${e.clientX - rect.left}px`);
                card.style.setProperty('--mouse-y', `${e.clientY - rect.top}px`);
            });
        });
    }

    // ===== ACTIVE NAV LINK ON SCROLL =====
    function initActiveNav() {
        const sections = document.querySelectorAll('section[id]');
        const navLinks = document.querySelectorAll('.navbar__link');

        window.addEventListener('scroll', () => {
            let current = '';
            sections.forEach(section => {
                const sectionTop = section.offsetTop - 120;
                if (window.scrollY >= sectionTop) {
                    current = section.getAttribute('id');
                }
            });

            navLinks.forEach(link => {
                link.classList.remove('active');
                if (link.dataset.section === current) {
                    link.classList.add('active');
                }
            });
        });
    }

    // ===== KEYBOARD SHORTCUT (Ctrl+K) =====
    function initSearchShortcut() {
        document.addEventListener('keydown', (e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === 'k') {
                e.preventDefault();
                const searchInput = document.getElementById('searchInput');
                if (searchInput) searchInput.focus();
            }
        });
    }

    // ===== SMOOTH SCROLL FOR NAV =====
    function initSmoothScroll() {
        document.querySelectorAll('a[href^="#"]').forEach(anchor => {
            anchor.addEventListener('click', (e) => {
                e.preventDefault();
                const target = document.querySelector(anchor.getAttribute('href'));
                if (target) {
                    target.scrollIntoView({ behavior: 'smooth', block: 'start' });
                }
            });
        });
    }

    // ===== LIVE REAL MARKET DATA TICKS & HYDRATION =====
    function initLivePriceUpdates() {
        if (window.apiClient) {
            window.apiClient.connectWebSocket();
            window.apiClient.onTick((ticks) => {
                ticks.forEach(t => {
                    // Display verified or clearly-labelled simulated-live ticks anchored to verified quotes.
                    if (!t) return;
                    if (t.is_synthetic) return;
                    const price = Number(t.price);
                    if (!Number.isFinite(price)) return;
                    const symbols = {
                        'NIFTY 50': ['heroNiftyVal', 'heroNiftyChange'],
                        'SENSEX': ['heroSensexVal', 'heroSensexChange'],
                        'BANK NIFTY': ['heroBankNiftyVal', 'heroBankNiftyChange']
                    };
                    const ids = symbols[t.symbol];
                    if (!ids) return;
                    const valEl = document.getElementById(ids[0]);
                    const chgEl = document.getElementById(ids[1]);
                    if (valEl) valEl.textContent = price.toLocaleString('en-IN');
                    if (chgEl) {
                        const pct = Number(t.change_pct);
                        chgEl.textContent = Number.isFinite(pct) ? formatTickerChange(pct) : '—';
                        chgEl.className = 'hero__mini-chart-change' + (Number.isFinite(pct) ? (pct >= 0 ? ' positive' : ' negative') : '');
                    }
                });
            });

            // Hydrate category cards with real live market data
            Promise.all([
                window.apiClient.getQuote('BTCUSDT'),
                window.apiClient.getQuote('ETHUSDT'),
                window.apiClient.getBreadth()
            ]).then(([btc, eth, breadth]) => {
                const catCrypto = document.getElementById('catCrypto');
                if (catCrypto) {
                    const stats = catCrypto.querySelectorAll('.category-card__stat span');
                    if (stats.length >= 2) {
                        stats[0].textContent = Number.isFinite(Number(btc?.price)) && Number(btc.price) > 0
                            ? '$' + Number(btc.price).toLocaleString('en-IN')
                            : '—';
                        stats[1].textContent = Number.isFinite(Number(eth?.price)) && Number(eth.price) > 0
                            ? '$' + Number(eth.price).toLocaleString('en-IN')
                            : '—';
                    }
                }
                const catStocks = document.getElementById('catStocks');
                if (catStocks) {
                    const stats = catStocks.querySelectorAll('.category-card__stat span');
                    const advances = Number(breadth?.advances);
                    const declines = Number(breadth?.declines);
                    if (stats.length >= 2) {
                        stats[0].textContent = Number.isFinite(advances) && Number.isFinite(declines)
                            ? `▲ ${advances.toLocaleString('en-IN')} / ▼ ${declines.toLocaleString('en-IN')}`
                            : '—';
                        stats[1].textContent = Number.isFinite(advances) && Number.isFinite(declines) ? 'available' : 'unavailable';
                    }
                }
                const tracked = document.getElementById('heroTrackedCount');
                if (tracked) {
                    window.apiClient.getStocksCatalog().then(list => {
                        tracked.textContent = Array.isArray(list) ? String(list.length) : '—';
                    }).catch(() => { tracked.textContent = '—'; });
                }
            }).catch(() => {
                const catStocks = document.getElementById('catStocks');
                const feed = catStocks?.querySelectorAll('.category-card__stat span')[1];
                if (feed) feed.textContent = 'unavailable';
            });
        }
    }

    // ===== INITIALIZE EVERYTHING =====
    initTicker();
    initNavbarScroll();
    initMobileNav();
    initHeroCharts();
    initMarketTabs();
    initTrendingTabs();
    initPredictionChart();
    animateCounters();
    initScrollReveal();
    initCardGlow();
    initActiveNav();
    initSearchShortcut();
    initSmoothScroll();
    initLivePriceUpdates();

    // Redraw charts on resize
    let resizeTimeout;
    window.addEventListener('resize', () => {
        clearTimeout(resizeTimeout);
        resizeTimeout = setTimeout(() => {
            initHeroCharts();
            initPredictionChart();
            // Re-render current tab charts
            const activeMarketTab = document.querySelector('#marketTabs .tab.active');
            if (activeMarketTab) renderIndices(activeMarketTab.dataset.tab);
            const activeTrendingTab = document.querySelector('#trendingTabs .tab.active');
            if (activeTrendingTab) renderStocksTable(activeTrendingTab.dataset.tab);
        }, 250);
    });
});

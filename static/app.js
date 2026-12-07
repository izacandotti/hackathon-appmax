(() => {
  'use strict';

  // -------------------------------------------------------------------------
  // Estado global da aplicação
  // -------------------------------------------------------------------------
  const state = {
    view: 'analise', // 'entrada' | 'analise' | 'fila' | 'tabela' | 'metodo' | 'configuracoes'
    results: [],
    summary: {
      total: 0,
      prontas: 0,
      revisao_humana: 0,
      bloqueadas: 0,
      nao_analisaveis: 0,
      by_squad: { Enterprise: 0, Growth: 0, Digital: 0, 'Long tail': 0, 'Não analisável': 0 },
    },
    defaultCsv: { exists: false, filename: '', count: 0, preview: [] },
    job: { active: false, job_id: null, processed: 0, total: 0, current_url: '', in_flight: [], elapsed_s: 0, eta_s: null, status: 'idle', message: '' },
    recentKeys: new Set(),
    config: {
      llm_provider: 'anthropic',
      llm_model: 'claude-sonnet-5-5',
      llm_effort: 'low',
      api_key_configured: false,
      prompt_version: 'v1',
      usar_ia_default: true,
      usar_externas_default: true,
    },
    settings: {
      usar_ia: true,
      usar_externas: true,
    },
    filterSquad: 'all',
    filterStatusGroup: 'all', // 'all' | 'prontas' | 'revisao_humana' | 'bloqueadas' | 'nao_analisaveis'
    searchQuery: '',
    selectedKey: null, // `${id}::${url_original}`
    autoOpenEditKey: null, // abre o editor do card automaticamente após coleta manual
    pendingCsv: null,  // { filename, rows: [{id, url_bruta}] }
    pendingUrls: [],   // string[]
    ranking: null,     // resposta de GET /api/ranking (Leads x Produtos)
    selectedProductId: null,
    rankingPotencial: null, // resposta de GET /api/ranking-potencial
    rankingPotSquad: 'all',
    rankingPotShowBlocked: true,
    presentationCache: new Map(),
    docs: null,
    docTab: 'metodo',
    eventSource: null,
    toastTimer: null,
  };

  // -------------------------------------------------------------------------
  // Utilitários de segurança, formatação e mapeamento de squad/risco
  // -------------------------------------------------------------------------
  function esc(val) {
    return String(val ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function safeHttpUrl(raw) {
    const str = String(raw || '').trim();
    if (!str) return '';
    try {
      const candidate = /^https?:\/\//i.test(str) ? str : `https://${str}`;
      const u = new URL(candidate);
      if (u.protocol === 'http:' || u.protocol === 'https:') return u.href;
    } catch (_) {
      return '';
    }
    return '';
  }

  function clickableUrl(r) {
    const norm = String(r?.url_normalizada || '').trim();
    if (/^https?:\/\//i.test(norm)) return safeHttpUrl(norm);
    const orig = String(r?.url_original || '').trim();
    if (/^https?:\/\//i.test(orig)) return safeHttpUrl(orig);
    if (orig && orig.includes('.') && !orig.includes(' ') && !orig.startsWith('@') && !orig.includes('@')) {
      return safeHttpUrl(`https://${orig}`);
    }
    return '';
  }

  function displayDomain(r) {
    const u = clickableUrl(r);
    if (u) {
      try {
        const parsed = new URL(u);
        const host = parsed.hostname.replace(/^www\./i, '');
        const path = parsed.pathname && parsed.pathname !== '/' ? parsed.pathname.replace(/\/$/, '') : '';
        return path && path.length <= 28 ? `${host}${path}` : host;
      } catch (_) {}
    }
    if (r?.dominio && r.dominio !== 'desconhecido') return r.dominio;
    return String(r?.url_original || '—').replace(/^https?:\/\//i, '').replace(/^www\./i, '');
  }

  function displayStoreName(r) {
    const nome = String(r?.nome_loja || '').trim();
    if (nome && nome.toLowerCase() !== 'desconhecido') return nome;
    const dom = String(r?.dominio || '').trim();
    if (dom && dom.toLowerCase() !== 'desconhecido') {
      const base = dom.split('.')[0];
      return base ? base.charAt(0).toUpperCase() + base.slice(1) : dom;
    }
    return displayDomain(r) || `ID ${r?.id ?? '—'}`;
  }

  function itemKey(r) {
    return `${r?.id ?? ''}::${r?.url_original ?? ''}`;
  }

  function squadBucket(r) {
    if (r?.status !== 'ok') return 'Não analisável';
    const sq = String(r?.squad || '').toLowerCase();
    if (sq.includes('enterprise')) return 'Enterprise';
    if (sq.includes('growth')) return 'Growth';
    if (sq.includes('digital')) return 'Digital';
    if (sq.includes('long tail') || sq.includes('longtail')) return 'Long tail';
    return 'Não analisável';
  }

  const SQUAD_META = {
    Enterprise: { bg: 'bg-squad-enterprise', text: 'text-on-squad-enterprise', dot: 'bg-squad-enterprise', letter: 'E', hover: 'hover:bg-squad-enterprise/60' },
    Growth: { bg: 'bg-squad-growth', text: 'text-on-squad-growth', dot: 'bg-squad-growth', letter: 'G', hover: 'hover:bg-squad-growth/60' },
    Digital: { bg: 'bg-squad-digital', text: 'text-on-squad-digital', dot: 'bg-squad-digital', letter: 'D', hover: 'hover:bg-squad-digital/60' },
    'Long tail': { bg: 'bg-squad-longtail', text: 'text-on-squad-longtail', dot: 'bg-squad-longtail', letter: 'L', hover: 'hover:bg-squad-longtail/60' },
    'Não analisável': { bg: 'bg-squad-unanalyzable', text: 'text-on-squad-unanalyzable', dot: 'bg-risk-unknown', letter: '–', hover: 'hover:bg-squad-unanalyzable' },
  };

  function getSquadMeta(r) {
    return SQUAD_META[squadBucket(r)] || SQUAD_META['Não analisável'];
  }

  function statusLabelPt(status) {
    const map = {
      ok: 'Analisada',
      fora_do_ar: 'Fora do ar',
      rede_social: 'Rede social',
      duplicado: 'Duplicado',
      bloqueado: 'Bloqueado (403)',
      invalida: 'URL inválida',
      erro_analise: 'Erro na análise',
    };
    return map[status] || status || 'Não analisável';
  }

  function riskMeta(r) {
    if (r?.status !== 'ok') {
      return { dot: 'bg-risk-unknown', shortLabel: 'indisponível', longLabel: 'não analisável', score: null };
    }
    const score = typeof r.risco === 'number' ? r.risco : (Number.isFinite(Number(r.risco)) ? Number(r.risco) : null);
    const nivel = r.nivel_risco;
    if (nivel === 'bloqueado') {
      return { dot: 'bg-risk-blocked', shortLabel: 'bloqueado', longLabel: 'bloqueado', score };
    }
    if (nivel === 'revisao_humana') {
      return { dot: 'bg-risk-review', shortLabel: 'revisão', longLabel: 'revisão humana', score };
    }
    if (score === null) {
      return { dot: 'bg-risk-unknown', shortLabel: 'desconhecido', longLabel: 'desconhecido', score: null };
    }
    if (score >= 40) {
      return { dot: 'bg-risk-review', shortLabel: 'atenção', longLabel: 'atenção', score };
    }
    return { dot: 'bg-risk-low', shortLabel: 'baixo', longLabel: 'baixo', score };
  }

  function confidenceLabel(conf) {
    const map = { alta: 'Alta', media: 'Média', baixa: 'Baixa', desconhecido: '—' };
    return map[String(conf || '').toLowerCase()] || String(conf || '—');
  }

  function shortDate(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso).slice(0, 10);
    return d.toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit' });
  }

  function shortProductName(name) {
    const map = {
      'Recuperação de Pix': 'Pix',
      'Recuperação de carrinho abandonado': 'Carrinho',
      'Store Credits (cashback)': 'Cashback',
      'Antifraude com IA': 'Antifraude',
      'Recuperação de negados no cartão': 'Negados',
      'Recuperação de chargeback': 'Chargeback',
      'Pagamentos (cartão, Pix e boleto)': 'Pagamentos',
      'Checkout e link de pagamento': 'Link',
      'Compra Protegida': 'Compra Protegida',
    };
    return map[name] || name;
  }

  function announce(msg, urgent = false) {
    const el = document.getElementById(urgent ? 'sr-alert' : 'sr-status');
    if (!el) return;
    el.textContent = '';
    requestAnimationFrame(() => { el.textContent = msg; });
  }

  function showToast(msg, tone = 'ok') {
    const banner = document.getElementById('toast-banner');
    const dot = document.getElementById('toast-dot');
    const text = document.getElementById('toast-text');
    if (!banner || !dot || !text) return;
    const toneMap = { ok: 'bg-risk-low', warn: 'bg-risk-review', error: 'bg-risk-blocked' };
    dot.className = `w-2 h-2 rounded-full shrink-0 ${toneMap[tone] || 'bg-risk-low'}`;
    text.textContent = msg;
    banner.classList.remove('hidden');
    announce(msg, tone === 'error');
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => banner.classList.add('hidden'), 5000);
  }

  // -------------------------------------------------------------------------
  // Filtros
  // -------------------------------------------------------------------------
  const SUMMARY_FILTER_LABELS = {
    prontas: 'Prontas para prospecção',
    revisao_humana: 'Revisão humana',
    bloqueadas: 'Bloqueadas',
    nao_analisaveis: 'Não analisáveis',
  };

  function matchesSummaryGroup(r, group) {
    if (!group || group === 'all') return true;
    if (group === 'prontas') return r?.status === 'ok' && r?.nivel_risco === 'ok';
    if (group === 'revisao_humana') return r?.status === 'ok' && r?.nivel_risco === 'revisao_humana';
    if (group === 'bloqueadas') return r?.status === 'ok' && r?.nivel_risco === 'bloqueado';
    if (group === 'nao_analisaveis') return r?.status !== 'ok';
    return true;
  }

  function getFilteredResults() {
    const q = state.searchQuery.trim().toLowerCase();
    return state.results.filter((r) => {
      if (state.filterSquad !== 'all' && squadBucket(r) !== state.filterSquad) return false;
      if (!matchesSummaryGroup(r, state.filterStatusGroup)) return false;
      if (!q) return true;
      const hay = [
        r.id,
        r.nome_loja,
        r.url_original,
        r.url_normalizada,
        r.dominio,
        r.segmento,
        Array.isArray(r.sinais_resumo?.categorias) ? r.sinais_resumo.categorias.join(' ') : '',
        r.squad,
        r.motivo_erro,
      ].map((v) => String(v || '').toLowerCase()).join(' ');
      return hay.includes(q);
    });
  }

  // -------------------------------------------------------------------------
  // Navegação e layout principal
  // -------------------------------------------------------------------------
  const PAGE_TITLES = {
    entrada: 'Entrada — Raio-X 360',
    analise: 'Análise: Cards — Raio-X 360',
    'ranking-potencial': 'Ranking de Potencial — Raio-X 360',
    tabela: 'Análise: Tabela — Raio-X 360',
    fila: 'Fila de Prospecção — Raio-X 360',
    ranking: 'Leads x Produtos — Raio-X 360',
    metodo: 'Critérios e Pesos — Raio-X 360',
    configuracoes: 'Configurações — Raio-X 360',
  };

  function setView(nextView, opts = {}) {
    let target = nextView;
    if (target === 'analise' && state.results.length === 0 && !state.job.active && !opts.forceCards) {
      target = 'entrada';
    }
    state.view = target;
    document.title = PAGE_TITLES[target] || 'Raio-X 360';

    // Ajustar placeholder da barra de busca
    const searchEl = document.getElementById('global-search');
    if (searchEl) {
      searchEl.placeholder = target === 'ranking' ? 'Buscar loja ou produto' : 'Buscar loja ou URL';
    }

    // Atualizar estado da sidebar
    const activeNavKey = target === 'entrada' ? 'analise' : target;
    document.querySelectorAll('.nav-btn').forEach((btn) => {
      const isCurrent = btn.getAttribute('data-nav') === activeNavKey;
      btn.setAttribute('aria-current', isCurrent ? 'page' : 'false');
      if (!isCurrent) btn.removeAttribute('aria-current');
      btn.classList.toggle('bg-sidebar-active', isCurrent);
      btn.classList.toggle('text-on-sidebar-active', isCurrent);
      btn.classList.toggle('text-ink-subtle', !isCurrent);
      btn.classList.toggle('hover:text-on-sidebar', !isCurrent);
      const ind = btn.querySelector('.nav-indicator');
      if (ind) ind.classList.toggle('hidden', !isCurrent);
      const starIcon = btn.querySelector('.nav-star-icon');
      if (starIcon) {
        starIcon.style.fontVariationSettings = isCurrent ? "'FILL' 1" : "'FILL' 0";
      }
    });

    // Alternar views visíveis
    const views = {
      entrada: 'view-entrada',
      analise: 'view-cards',
      'ranking-potencial': 'view-ranking-potencial',
      tabela: 'view-tabela',
      fila: 'view-fila',
      ranking: 'view-ranking',
      metodo: 'view-metodo',
      configuracoes: 'view-configuracoes',
    };
    Object.entries(views).forEach(([k, id]) => {
      const el = document.getElementById(id);
      if (el) el.classList.toggle('hidden', k !== target);
    });

    // Coluna direita (~340px) ativa na visão Análise (Cards) e na visão Leads x Produtos
    const showRightCards = target === 'analise';
    const showRightRanking = target === 'ranking';
    const showAnyRight = showRightCards || showRightRanking;
    document.getElementById('right-panel')?.classList.toggle('hidden', !showRightCards);
    document.getElementById('right-panel-ranking')?.classList.toggle('hidden', !showRightRanking);
    document.getElementById('workspace-shell')?.classList.toggle('xl:grid-cols-[1fr_340px]', showAnyRight);

    if (target === 'metodo' && !state.docs) {
      loadDocs();
    }
    if (target === 'ranking') {
      loadRanking();
    }
    if (target === 'ranking-potencial') {
      loadRankingPotencial();
    }

    renderCurrentView();
  }

  function formatSeconds(sec) {
    if (sec === null || sec === undefined || Number.isNaN(Number(sec))) return '';
    const s = Math.max(0, Math.round(Number(sec)));
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return `${m}m ${rem < 10 ? '0' : ''}${rem}s`;
  }

  function renderLiveBanner() {
    const banner = document.getElementById('live-batch-banner');
    if (!banner) return;
    const job = state.job || {};
    if (!job.active) {
      banner.classList.add('hidden');
      return;
    }
    banner.classList.remove('hidden');
    const proc = job.processed || 0;
    const tot = job.total || 0;
    const pct = tot > 0 ? Math.round((proc / tot) * 100) : 0;

    const titleEl = document.getElementById('live-banner-title');
    if (titleEl) {
      titleEl.textContent = `Processando ao vivo · ${proc} de ${tot} concluídas (${pct}%) — resultados já disponíveis abaixo`;
    }
    const etaEl = document.getElementById('live-banner-eta');
    if (etaEl) {
      const bits = [];
      if (job.elapsed_s > 0) bits.push(`tempo ${formatSeconds(job.elapsed_s)}`);
      if (job.eta_s != null && proc > 0 && proc < tot) bits.push(`~${formatSeconds(job.eta_s)} restantes`);
      etaEl.textContent = bits.join(' · ');
    }
    const barEl = document.getElementById('live-banner-bar');
    if (barEl) barEl.style.width = `${Math.max(4, pct)}%`;

    const inflightEl = document.getElementById('live-banner-inflight');
    if (inflightEl) {
      const fl = job.in_flight || [];
      if (fl.length > 0) {
        inflightEl.innerHTML = `<span class="text-ink-muted">Em andamento agora:</span>` + fl.map((it) => {
          const dom = String(it.url_bruta || '').replace(/^https?:\/\//i, '').replace(/^www\./i, '').slice(0, 34);
          return `<span class="inline-flex items-center gap-1 rounded-full bg-lilac-tint text-ink-primary px-gutter-sm py-0.5 text-label-sm">
            <span class="w-1.5 h-1.5 rounded-full bg-lilac-accent pulse-dot" aria-hidden="true"></span>
            <span>${esc(dom || `id ${it.id}`)}</span>
          </span>`;
        }).join('');
      } else {
        inflightEl.innerHTML = `<span class="text-ink-muted">${esc(job.message || 'Preparando próximas URLs…')}</span>`;
      }
    }
  }

  function renderCurrentView(opts = {}) {
    renderLiveBanner();
    renderRightPanel();
    renderEntradaState();
    renderConfigView();
    if (state.view === 'analise') renderCardsView();
    if (state.view === 'ranking-potencial') renderRankingPotencialView();
    if (state.view === 'tabela') renderTableView();
    if (state.view === 'fila') renderFilaView(opts);
    if (state.view === 'ranking') renderRankingView();
  }

  // -------------------------------------------------------------------------
  // Renderização: Pills de filtro por squad
  // -------------------------------------------------------------------------
  function renderSquadFilterPills(containerId, compact = false) {
    const container = document.getElementById(containerId);
    if (!container) return;
    const s = state.summary;
    const bs = s.by_squad || {};

    const items = [
      { key: 'all', label: 'Todas', count: s.total, dot: null },
      { key: 'Enterprise', label: 'Enterprise', count: bs.Enterprise || 0, dot: 'bg-squad-enterprise' },
      { key: 'Growth', label: 'Growth', count: bs.Growth || 0, dot: 'bg-squad-growth' },
      { key: 'Digital', label: 'Digital', count: bs.Digital || 0, dot: 'bg-squad-digital' },
      { key: 'Long tail', label: 'Long tail', count: bs['Long tail'] || 0, dot: 'bg-squad-longtail' },
    ];
    if ((bs['Não analisável'] || 0) > 0) {
      items.push({ key: 'Não analisável', label: 'Não analisável', count: bs['Não analisável'] || 0, dot: 'bg-risk-unknown' });
    }

    const pad = compact ? 'px-gutter-sm py-1 text-label-sm' : 'px-gutter-md py-gutter-xs text-label-md';
    container.innerHTML = items.map((it) => {
      const active = state.filterSquad === it.key;
      const cls = active
        ? `bg-primary text-on-primary`
        : `bg-surface text-ink-primary hover:bg-surface-muted`;
      const countCls = active ? 'text-ink-subtle' : 'text-ink-muted';
      const dotHtml = it.dot ? `<span class="w-2 h-2 rounded-full ${it.dot}" aria-hidden="true"></span>` : '';
      return `
        <button type="button" data-squad-filter="${esc(it.key)}" aria-pressed="${active ? 'true' : 'false'}"
          class="inline-flex items-center gap-gutter-sm rounded-full font-label transition-colors duration-state-change ${pad} ${cls}">
          ${dotHtml}
          <span>${esc(it.label)}</span>
          <span class="tabular-nums ${countCls}">${it.count}</span>
        </button>
      `;
    }).join('');

    container.querySelectorAll('[data-squad-filter]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const nextSquad = btn.getAttribute('data-squad-filter') || 'all';
        state.filterSquad = nextSquad;
        if (nextSquad === 'all' && state.filterStatusGroup !== 'all') {
          state.filterStatusGroup = 'all';
        }
        renderCurrentView();
      });
    });
  }

  // -------------------------------------------------------------------------
  // Renderização: VIEW 1 — ENTRADA
  // -------------------------------------------------------------------------
  function renderEntradaState() {
    const useDefBtn = document.getElementById('entrada-use-default-btn');
    if (useDefBtn) {
      useDefBtn.classList.toggle('hidden', !state.defaultCsv.exists);
      if (state.defaultCsv.exists) {
        useDefBtn.textContent = `Usar ${state.defaultCsv.path || state.defaultCsv.filename} (${state.defaultCsv.count})`;
      }
    }
    const loadedBox = document.getElementById('entrada-csv-loaded');
    if (loadedBox) {
      if (state.pendingCsv) {
        loadedBox.classList.remove('hidden');
        document.getElementById('entrada-csv-name').textContent = state.pendingCsv.filename;
        document.getElementById('entrada-csv-count').textContent = `${state.pendingCsv.rows.length} URLs`;
        updateEntradaRunButton();
      } else {
        loadedBox.classList.add('hidden');
      }
    }
  }

  function updateEntradaRunButton() {
    const btn = document.getElementById('entrada-run-csv-btn');
    const sel = document.getElementById('entrada-limit-select');
    if (!btn || !sel || !state.pendingCsv) return;
    const lim = parseInt(sel.value, 10) || 0;
    const count = lim > 0 ? Math.min(lim, state.pendingCsv.rows.length) : state.pendingCsv.rows.length;
    btn.textContent = `Analisar ${count} URL${count === 1 ? '' : 's'}`;
  }

  function sortByInsertionOrder(list) {
    return [...list].sort((a, b) => {
      const aOrd = Number(a?.ordem_insercao);
      const bOrd = Number(b?.ordem_insercao);
      if (Number.isFinite(aOrd) && aOrd > 0 && Number.isFinite(bOrd) && bOrd > 0 && aOrd !== bOrd) {
        return aOrd - bOrd;
      }
      const aMan = a?.origem_entrada === 'manual' ? 1 : 0;
      const bMan = b?.origem_entrada === 'manual' ? 1 : 0;
      if (aMan !== bMan) return aMan - bMan;
      const aId = /^\d+$/.test(String(a?.id || '')) ? parseInt(a.id, 10) : 999999;
      const bId = /^\d+$/.test(String(b?.id || '')) ? parseInt(b.id, 10) : 999999;
      if (aId !== bId) return aId - bId;
      return String(a?.id || '').localeCompare(String(b?.id || ''), 'pt-BR');
    });
  }

  function sortByMostRecent(list) {
    return sortByInsertionOrder(list).reverse();
  }

  function buildInsertionLabelsMap(allResults) {
    const ordered = sortByInsertionOrder(allResults || []);
    const map = new Map();
    ordered.forEach((r, idx) => {
      const pos = idx + 1;
      const isManual = r?.origem_entrada === 'manual';
      const label = isManual
        ? `Adicionada à mão · ${pos}ª`
        : `${pos}ª do CSV · id ${r?.id ?? pos}`;
      map.set(itemKey(r), { pos, isManual, label });
    });
    return map;
  }

  // -------------------------------------------------------------------------
  // Renderização: VIEW 2 — ANÁLISE (CARDS, ordem de inserção)
  // -------------------------------------------------------------------------
  function renderCardsView() {
    const s = state.summary;
    const job = state.job || {};
    const titleEl = document.getElementById('cards-title');
    const subEl = document.getElementById('cards-subtitle');
    if (titleEl) {
      if (job.active && job.total > 0) {
        titleEl.textContent = `Raio-X de ${s.total} de ${job.total} lojas`;
      } else {
        titleEl.textContent = `Raio-X de ${s.total} ${s.total === 1 ? 'loja' : 'lojas'}`;
      }
    }
    if (subEl) {
      const statusLabel = SUMMARY_FILTER_LABELS[state.filterStatusGroup] || '';
      const activeBadge = statusLabel
        ? ` <span class="inline-flex items-center gap-gutter-xs rounded-full bg-lilac-tint text-ink-primary px-gutter-sm py-0.5 ml-1 font-label text-label-sm align-middle"><span>Filtro: ${esc(statusLabel)}</span><button type="button" id="cards-clear-summary-filter" aria-label="Remover filtro de resumo" class="hover:opacity-70 font-semibold leading-none">&times;</button></span>`
        : '';
      subEl.innerHTML = `Mais recentes no topo: as lojas adicionadas por último aparecem primeiro. Para ver por potencial, abra <button type="button" id="cards-goto-ranking-btn" class="font-semibold text-ink-primary underline underline-offset-4 hover:opacity-80">Ranking</button>.${activeBadge}`;
      document.getElementById('cards-goto-ranking-btn')?.addEventListener('click', () => setView('ranking-potencial'));
      document.getElementById('cards-clear-summary-filter')?.addEventListener('click', () => {
        state.filterStatusGroup = 'all';
        renderCurrentView();
      });
    }

    renderSquadFilterPills('cards-squad-filters');

    const grid = document.getElementById('cards-grid');
    if (!grid) return;

    const insertionMap = buildInsertionLabelsMap(state.results);
    const filtrados = sortByMostRecent(getFilteredResults());
    const inflight = (job.active && state.filterSquad === 'all' && state.filterStatusGroup === 'all' && !state.searchQuery.trim())
      ? (job.in_flight || [])
      : [];

    if (filtrados.length === 0 && inflight.length === 0) {
      const hasAnyFilter = state.filterSquad !== 'all' || state.filterStatusGroup !== 'all' || Boolean(state.searchQuery.trim());
      grid.innerHTML = `
        <div class="md:col-span-2 rounded-lg bg-surface p-gutter-xl text-center flex flex-col items-center gap-gutter-sm">
          <p class="font-headline text-headline-sm text-ink-primary">${job.active ? 'Iniciando análise das primeiras lojas…' : 'Nenhuma loja encontrada neste filtro'}</p>
          <p class="text-body-sm text-ink-muted">${job.active ? 'Os cards aparecerão aqui automaticamente à medida que cada URL for concluída.' : 'Limpe a busca ou os filtros de squad e resumo para ver todas as lojas do lote.'}</p>
          ${hasAnyFilter ? `<button type="button" id="cards-reset-filters-btn" class="mt-gutter-xs rounded-full bg-primary text-on-primary px-gutter-md py-gutter-xs font-label text-label-md hover:bg-ink-secondary transition-colors duration-state-change">Mostrar todas as lojas</button>` : ''}
        </div>
      `;
      document.getElementById('cards-reset-filters-btn')?.addEventListener('click', () => {
        state.filterSquad = 'all';
        state.filterStatusGroup = 'all';
        state.searchQuery = '';
        const searchInput = document.getElementById('global-search');
        if (searchInput) searchInput.value = '';
        document.getElementById('clear-search-btn')?.classList.add('hidden');
        renderCurrentView();
      });
      return;
    }

    const inflightCardsHtml = inflight.map((it) => {
      const dom = String(it.url_bruta || '').replace(/^https?:\/\//i, '').replace(/^www\./i, '').slice(0, 42);
      return `
        <article class="rounded-lg bg-surface border border-dashed border-lilac-accent p-gutter-lg flex flex-col justify-between gap-gutter-lg">
          <header class="flex items-center justify-between gap-gutter-sm">
            <div class="flex items-center gap-gutter-sm min-w-0">
              <span class="w-8 h-8 rounded-full bg-lilac-tint text-ink-primary inline-flex items-center justify-center shrink-0">
                <span class="w-2.5 h-2.5 rounded-full bg-lilac-accent pulse-dot" aria-hidden="true"></span>
              </span>
              <span class="text-label-lg text-ink-secondary truncate">Analisando agora…</span>
            </div>
            <span class="inline-flex items-center rounded-full bg-lilac-tint text-ink-primary px-gutter-md py-gutter-xs font-label text-label-sm tabular-nums shrink-0">
              id ${esc(it.id)}
            </span>
          </header>
          <div class="min-w-0">
            <h2 class="font-headline text-headline-md text-ink-primary mb-gutter-xs truncate" title="${esc(dom)}">${esc(dom || 'Coletando…')}</h2>
            <p class="text-body-sm text-ink-muted">Coletando site, fontes externas e extraindo sinais com IA…</p>
          </div>
          <footer>
            <div class="w-full h-1.5 rounded-full bg-surface-muted overflow-hidden">
              <div class="h-full w-2/3 bg-lilac-accent/70 rounded-full pulse-dot"></div>
            </div>
          </footer>
        </article>
      `;
    }).join('');

    const doneCardsHtml = filtrados.map((r) => {
      const sm = getSquadMeta(r);
      const ok = r.status === 'ok';
      const url = clickableUrl(r);
      const dom = displayDomain(r);
      const loja = displayStoreName(r);
      const key = itemKey(r);
      const arriveCls = state.recentKeys.has(key) ? 'card-arrive' : '';
      const insInfo = insertionMap.get(key) || { label: `id ${r.id ?? '—'}` };

      if (!ok) {
        const motivo = r.motivo_erro || 'Não foi possível coletar a página.';
        const canManual = r.status === 'bloqueado' || r.status === 'fora_do_ar';
        return `
          <article class="rounded-lg ${sm.bg} ${sm.text} ${arriveCls} p-gutter-lg flex flex-col justify-between gap-gutter-lg">
            <header class="flex items-center justify-between gap-gutter-sm">
              <div class="flex items-center gap-gutter-sm min-w-0">
                <span class="w-8 h-8 rounded-full bg-surface text-ink-muted inline-flex items-center justify-center font-label text-label-md shrink-0">–</span>
                <span class="text-label-lg text-ink-secondary truncate">Não analisável</span>
              </div>
              <span class="inline-flex items-center rounded-full bg-surface text-ink-primary px-gutter-md py-gutter-xs font-label text-label-sm shrink-0">
                ${esc(statusLabelPt(r.status))}
              </span>
            </header>
            <div class="min-w-0">
              <h2 class="font-headline text-headline-md text-ink-primary mb-gutter-xs truncate" title="${esc(loja)}">${esc(loja)}</h2>
              ${url
                ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer" class="inline-flex items-center text-body-sm text-ink-secondary underline underline-offset-4 hover:text-ink-primary break-all">${esc(dom)} ↗</a>`
                : `<span class="text-body-sm text-ink-secondary break-all">${esc(dom)}</span>`}
            </div>
            <footer class="flex items-end justify-between gap-gutter-md">
              <div class="flex flex-col gap-gutter-xs min-w-0">
                <p class="text-body-sm text-ink-secondary">${esc(motivo)}${canManual ? ' Abra o detalhe para coleta manual assistida.' : ''}</p>
                <span class="text-body-sm text-ink-secondary tabular-nums">${esc(insInfo.label)}</span>
              </div>
              <button type="button" data-open-store="${esc(key)}" aria-label="Abrir detalhes de ${esc(loja)}" class="w-10 h-10 rounded-full bg-primary text-on-primary inline-flex items-center justify-center shrink-0 hover:bg-ink-secondary transition-colors duration-state-change">
                <span class="material-symbols-outlined text-title-md" aria-hidden="true">arrow_forward</span>
              </button>
            </footer>
          </article>
        `;
      }

      const rm = riskMeta(r);
      const pot = r.potencial !== undefined && r.potencial !== 'desconhecido' ? r.potencial : '—';
      const risText = rm.score !== null ? `Risco ${rm.score} · ${rm.shortLabel}` : `Risco · ${rm.shortLabel}`;
      const squadLabel = squadBucket(r);
      const segRaw = String(r.segmento || '').trim();
      const segClean = (segRaw && segRaw.toLowerCase() !== 'desconhecido') ? segRaw : '';
      const catsCard = Array.isArray(r.sinais_resumo?.categorias)
        ? r.sinais_resumo.categorias.map((c) => String(c || '').trim()).filter((c) => c && c.toLowerCase() !== 'desconhecido')
        : [];
      const catsPillsHtml = catsCard.length > 0
        ? `<div class="mt-gutter-sm flex flex-wrap items-center gap-1.5">
            ${catsCard.slice(0, 4).map((c) => `<span class="inline-flex items-center rounded-full bg-surface/75 text-ink-primary px-2.5 py-0.5 font-label text-[11px] leading-4 max-w-full truncate">${esc(c)}</span>`).join('')}
            ${catsCard.length > 4 ? `<span class="text-[11px] text-ink-secondary font-label tabular-nums">+${catsCard.length - 4}</span>` : ''}
          </div>`
        : (segClean
          ? `<p class="mt-gutter-xs text-body-sm text-ink-secondary truncate" title="${esc(segClean)}">${esc(segClean)}</p>`
          : '');

      return `
        <article class="rounded-lg ${sm.bg} ${sm.text} ${arriveCls} p-gutter-lg flex flex-col justify-between gap-gutter-lg">
          <header class="flex items-center justify-between gap-gutter-sm">
            <div class="flex items-center gap-gutter-sm min-w-0">
              <span class="w-8 h-8 rounded-full bg-surface text-ink-primary inline-flex items-center justify-center font-label text-label-md shrink-0">${esc(sm.letter)}</span>
              <span class="text-label-lg text-ink-secondary truncate">${esc(squadLabel)}</span>
            </div>
            <span class="inline-flex items-center gap-1 rounded-full bg-surface text-ink-primary px-gutter-md py-gutter-xs font-label text-label-sm tabular-nums shrink-0">
              <strong class="font-semibold">${esc(pot)}</strong>
              <span class="text-ink-muted font-normal">potencial</span>
            </span>
          </header>
          <div class="min-w-0">
            <h2 class="font-headline text-headline-md text-ink-primary mb-gutter-xs truncate" title="${esc(loja)}">${esc(loja)}</h2>
            ${url
              ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer" class="inline-flex items-center text-body-sm text-ink-secondary underline underline-offset-4 hover:text-ink-primary break-all">${esc(dom)} ↗</a>`
              : `<span class="text-body-sm text-ink-secondary break-all">${esc(dom)}</span>`}
            ${catsPillsHtml}
          </div>
          <footer class="flex items-center justify-between gap-gutter-sm">
            <span class="inline-flex items-center gap-gutter-xs rounded-full bg-surface/80 text-ink-primary px-gutter-sm py-gutter-xs font-label text-label-sm tabular-nums whitespace-nowrap">
              <span class="w-2 h-2 rounded-full ${rm.dot}" aria-hidden="true"></span>
              <span>${esc(risText)}</span>
            </span>
            <div class="flex items-center gap-gutter-sm shrink-0">
              <span class="text-body-sm text-ink-secondary tabular-nums whitespace-nowrap">${esc(insInfo.label)}</span>
              <button type="button" data-open-store="${esc(key)}" aria-label="Abrir análise completa de ${esc(loja)}" class="w-10 h-10 rounded-full bg-primary text-on-primary inline-flex items-center justify-center hover:bg-ink-secondary transition-colors duration-state-change">
                <span class="material-symbols-outlined text-title-md" aria-hidden="true">arrow_forward</span>
              </button>
            </div>
          </footer>
        </article>
      `;
    }).join('');

    grid.innerHTML = inflightCardsHtml + doneCardsHtml;
    state.recentKeys.clear();

    grid.querySelectorAll('[data-open-store]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.selectedKey = btn.getAttribute('data-open-store');
        setView('fila');
      });
    });
  }

  // -------------------------------------------------------------------------
  // Renderização: COLUNA DIREITA (Nova análise + Resumo + Progresso)
  // -------------------------------------------------------------------------
  function renderRightPanel() {
    const s = state.summary;
    const total = s.total || 0;

    // Resumo
    const totLbl = document.getElementById('summary-total-label');
    if (totLbl) totLbl.textContent = `${total} ${total === 1 ? 'loja' : 'lojas'}`;
    document.getElementById('summary-prontas').textContent = String(s.prontas);
    document.getElementById('summary-revisao').textContent = String(s.revisao_humana);
    document.getElementById('summary-bloqueadas').textContent = String(s.bloqueadas);
    document.getElementById('summary-nao-analisaveis').textContent = String(s.nao_analisaveis);

    const clearSumBtn = document.getElementById('summary-filter-clear');
    if (clearSumBtn) {
      clearSumBtn.classList.toggle('hidden', state.filterStatusGroup === 'all');
    }
    document.querySelectorAll('[data-summary-filter]').forEach((btn) => {
      const grp = btn.getAttribute('data-summary-filter');
      const isActive = state.filterStatusGroup === grp;
      btn.setAttribute('aria-pressed', isActive ? 'true' : 'false');
      btn.classList.toggle('bg-lilac-tint', isActive);
      btn.classList.toggle('font-semibold', isActive);
      btn.classList.toggle('hover:bg-cream-ground', !isActive);
    });

    const bar = document.getElementById('summary-bar');
    if (bar) {
      bar.setAttribute(
        'aria-label',
        `Distribuição: ${s.prontas} prontas, ${s.revisao_humana} revisão humana, ${s.bloqueadas} bloqueadas, ${s.nao_analisaveis} não analisáveis`,
      );
      if (total === 0) {
        bar.innerHTML = `<span class="h-full w-full rounded-full bg-surface-muted"></span>`;
      } else {
        const segs = [
          { n: s.prontas, cls: 'bg-risk-low' },
          { n: s.revisao_humana, cls: 'bg-risk-review' },
          { n: s.bloqueadas, cls: 'bg-risk-blocked' },
          { n: s.nao_analisaveis, cls: 'bg-risk-unknown' },
        ].filter((x) => x.n > 0);
        bar.innerHTML = segs.map((seg) => {
          const pct = Math.max(4, Math.round((seg.n / total) * 100));
          return `<span class="h-full rounded-full ${seg.cls}" style="width: ${pct}%"></span>`;
        }).join('');
      }
    }

    // Fila pendente em "Nova análise"
    const csvInfo = document.getElementById('queue-csv-info');
    const defShortcut = document.getElementById('queue-default-shortcut');
    if (state.pendingCsv) {
      csvInfo.classList.remove('hidden');
      defShortcut.classList.add('hidden');
      document.getElementById('queue-csv-name').textContent = state.pendingCsv.filename;
      document.getElementById('queue-csv-count').textContent = `${state.pendingCsv.rows.length} URLs`;
    } else {
      csvInfo.classList.add('hidden');
      if (state.defaultCsv.exists) {
        defShortcut.classList.remove('hidden');
        document.getElementById('sidebar-default-count').textContent = `${state.defaultCsv.count} URLs`;
      } else {
        defShortcut.classList.add('hidden');
      }
    }

    const chipsWrap = document.getElementById('pending-chips');
    if (state.pendingUrls.length > 0) {
      chipsWrap.classList.remove('hidden');
      chipsWrap.innerHTML = state.pendingUrls.map((u, idx) => {
        const label = u.replace(/^https?:\/\//i, '').replace(/^www\./i, '').replace(/\/$/, '');
        return `
          <span class="inline-flex items-center gap-gutter-xs rounded-full bg-surface-muted text-on-surface-muted px-gutter-md py-gutter-xs font-label text-label-sm max-w-full">
            <span class="truncate max-w-[200px]">${esc(label)}</span>
            <button type="button" data-remove-pending="${idx}" aria-label="Remover ${esc(label)}" class="text-ink-secondary hover:text-ink-primary leading-none px-0.5">×</button>
          </span>
        `;
      }).join('');
      chipsWrap.querySelectorAll('[data-remove-pending]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const idx = parseInt(btn.getAttribute('data-remove-pending'), 10);
          state.pendingUrls.splice(idx, 1);
          renderRightPanel();
        });
      });
    } else {
      chipsWrap.classList.add('hidden');
      chipsWrap.innerHTML = '';
    }

    // Botão Analisar N URLs
    const runBtn = document.getElementById('run-queue-btn');
    const csvLimit = parseInt(document.getElementById('sidebar-limit-select')?.value || '20', 10) || 0;
    const csvCount = state.pendingCsv
      ? (csvLimit > 0 ? Math.min(csvLimit, state.pendingCsv.rows.length) : state.pendingCsv.rows.length)
      : 0;
    const queuedTotal = csvCount + state.pendingUrls.length;

    if (state.job.active) {
      runBtn.disabled = false;
      runBtn.textContent = 'Cancelar análise em andamento';
      runBtn.classList.remove('bg-primary', 'hover:bg-ink-secondary');
      runBtn.classList.add('bg-risk-blocked', 'hover:opacity-90');
    } else {
      runBtn.classList.add('bg-primary', 'hover:bg-ink-secondary');
      runBtn.classList.remove('bg-risk-blocked', 'hover:opacity-90');
      runBtn.disabled = queuedTotal === 0;
      runBtn.textContent = queuedTotal > 0
        ? `Analisar ${queuedTotal} URL${queuedTotal === 1 ? '' : 's'}`
        : 'Selecione CSV ou cole URL';
    }

    // Progresso
    const job = state.job;
    const pLabel = document.getElementById('progress-label');
    const pCount = document.getElementById('progress-count');
    const pFill = document.getElementById('progress-bar-fill');
    const pWrap = document.getElementById('progress-bar-wrap');
    const pCurRow = document.getElementById('progress-current-row');
    const pCurUrl = document.getElementById('progress-current-url');

    if (job.active) {
      const pct = job.total > 0 ? Math.round((job.processed / job.total) * 100) : 0;
      const flCount = (job.in_flight || []).length;
      pLabel.innerHTML = `<span class="w-2 h-2 rounded-full bg-lilac-accent pulse-dot shrink-0" aria-hidden="true"></span><span>Analisando (${flCount || 1} em paralelo)…</span>`;
      pCount.textContent = `${job.processed} de ${job.total}`;
      pFill.style.width = `${Math.max(4, pct)}%`;
      pWrap.setAttribute('aria-valuenow', String(pct));
      pCurRow.classList.remove('hidden');
      const etaTxt = job.eta_s != null && job.processed > 0 ? ` · ~${formatSeconds(job.eta_s)}` : '';
      pCurUrl.textContent = (job.current_url ? `${job.current_url}` : job.message) + etaTxt;
    } else {
      const doneTotal = state.results.length;
      pLabel.textContent = job.status === 'cancelled'
        ? 'Análise cancelada'
        : (doneTotal > 0 ? 'Última análise concluída' : 'Aguardando URLs');
      pCount.textContent = `${doneTotal} de ${doneTotal}`;
      pFill.style.width = doneTotal > 0 ? '100%' : '0%';
      pWrap.setAttribute('aria-valuenow', doneTotal > 0 ? '100' : '0');
      pCurRow.classList.add('hidden');
    }
  }

  // -------------------------------------------------------------------------
  // Renderização: VIEW 3 — TABELA (Exportável e Ordenável)
  // -------------------------------------------------------------------------
  function renderTableView() {
    const s = state.summary;
    document.getElementById('tabela-title').textContent = `Raio-X de ${s.total} ${s.total === 1 ? 'loja' : 'lojas'}`;
    renderSquadFilterPills('tabela-squad-filters');

    const filtrados = getFilteredResults();
    document.getElementById('tabela-count').textContent = `${filtrados.length} ${filtrados.length === 1 ? 'linha' : 'linhas'} · ordenadas pela fila`;

    const tbody = document.getElementById('tabela-tbody');
    if (!tbody) return;

    if (filtrados.length === 0) {
      tbody.innerHTML = `
        <tr>
          <td colspan="9" class="py-gutter-xl text-center text-ink-muted">Nenhuma loja corresponde aos filtros selecionados.</td>
        </tr>
      `;
      return;
    }

    tbody.innerHTML = filtrados.map((r) => {
      const ok = r.status === 'ok';
      const sm = getSquadMeta(r);
      const rm = riskMeta(r);
      const url = clickableUrl(r);
      const dom = displayDomain(r);
      const loja = ok ? displayStoreName(r) : '—';
      const key = itemKey(r);
      const squadLabel = squadBucket(r);
      const filaVal = r.posicao_fila ?? 999999;
      const idNum = Number.isFinite(Number(r.id)) ? Number(r.id) : 999999;
      const potVal = ok && typeof r.potencial === 'number' ? r.potencial : -1;
      const risVal = ok && rm.score !== null ? rm.score : 999;
      const prods = ok
        ? ((r.produtos_ordenados || []).slice(0, 3).map((p) => shortProductName(p.produto)).join(' · ') || '—')
        : '—';

      let obs = '—';
      if (!ok) {
        obs = r.motivo_erro ? `${statusLabelPt(r.status)} — ${r.motivo_erro}` : statusLabelPt(r.status);
      } else if (r.nivel_risco === 'bloqueado') {
        obs = 'Bloqueado pela política';
      } else if (r.nivel_risco === 'revisao_humana') {
        obs = 'Revisão humana';
      }

      return `
        <tr data-row-key="${esc(key)}">
          <td data-value="${filaVal}" class="py-gutter-md pr-gutter-md tabular-nums text-ink-primary whitespace-nowrap">#${esc(r.posicao_fila ?? '—')}</td>
          <td data-value="${idNum}" class="py-gutter-md px-gutter-sm tabular-nums text-ink-muted whitespace-nowrap">${esc(r.id ?? '—')}</td>
          <td data-value="${esc(loja)}" class="py-gutter-md px-gutter-sm">
            <button type="button" data-open-store="${esc(key)}" class="text-left font-label text-label-md ${ok ? 'font-semibold text-ink-primary hover:underline underline-offset-4' : 'text-ink-muted hover:text-ink-primary'}">
              ${esc(loja)}
            </button>
          </td>
          <td class="py-gutter-md px-gutter-sm">
            ${url
              ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer" class="underline underline-offset-4 text-ink-secondary hover:text-ink-primary whitespace-nowrap">${esc(dom)} ↗</a>`
              : `<span class="text-ink-secondary">${esc(dom)}</span>`}
          </td>
          <td data-value="${esc(squadLabel)}" class="py-gutter-md px-gutter-sm whitespace-nowrap">
            <span class="inline-flex items-center rounded-full ${sm.bg} ${sm.text} px-gutter-sm py-gutter-xs font-label text-label-sm">${esc(squadLabel)}</span>
          </td>
          <td data-value="${potVal}" class="py-gutter-md px-gutter-sm tabular-nums font-semibold ${ok ? 'text-ink-primary' : 'text-ink-muted'}">${ok && potVal >= 0 ? potVal : '—'}</td>
          <td data-value="${risVal}" class="py-gutter-md px-gutter-sm tabular-nums whitespace-nowrap">
            ${ok
              ? `<span class="inline-flex items-center gap-gutter-xs text-ink-primary"><span class="w-2 h-2 rounded-full ${rm.dot}" aria-hidden="true"></span><span>${rm.score !== null ? rm.score : '—'} · ${esc(rm.shortLabel)}</span></span>`
              : `<span class="text-ink-muted">—</span>`}
          </td>
          <td class="py-gutter-md px-gutter-sm text-ink-secondary">${esc(prods)}</td>
          <td class="py-gutter-md pl-gutter-md ${ok && obs === '—' ? 'text-ink-muted' : 'text-ink-secondary'} max-w-[260px] truncate" title="${esc(obs)}">${esc(obs)}</td>
        </tr>
      `;
    }).join('');

    tbody.querySelectorAll('[data-open-store]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.selectedKey = btn.getAttribute('data-open-store');
        setView('fila');
      });
    });

    // Resetar cabeçalho de ordenação para Fila ascendente após reconstrução por filtro
    const table = document.getElementById('results-table');
    if (table) {
      [...table.tHead.rows[0].cells].forEach((th, idx) => {
        if (idx === 0) th.setAttribute('aria-sort', 'ascending');
        else th.removeAttribute('aria-sort');
      });
    }
  }

  // Ordenação acessível da tabela (Modern Web Guidance: invoker command + fallback + moveBefore)
  const ptCollator = new Intl.Collator('pt-BR', { numeric: true, sensitivity: 'base' });

  function setupSortableTable() {
    const table = document.getElementById('results-table');
    if (!table) return;

    function sortBy(button) {
      const th = button.closest('th');
      const tbody = table.tBodies[0];
      if (!th || !tbody) return;
      const rows = [...tbody.rows].filter((tr) => tr.cells.length > 1);
      if (rows.length <= 1) return;

      const direction = th.getAttribute('aria-sort') === 'ascending' ? 'descending' : 'ascending';
      for (const header of table.tHead.rows[0].cells) header.removeAttribute('aria-sort');
      th.setAttribute('aria-sort', direction);

      const index = th.cellIndex;
      const type = th.dataset.type || 'text';
      const factor = direction === 'ascending' ? 1 : -1;

      const keyed = rows.map((row) => {
        const cell = row.cells[index];
        const raw = cell?.dataset.value ?? cell?.textContent.trim() ?? '';
        return { row, val: type === 'number' ? Number(raw) : raw };
      });

      keyed.sort((a, b) => (
        type === 'number'
          ? factor * ((Number.isNaN(a.val) ? 0 : a.val) - (Number.isNaN(b.val) ? 0 : b.val))
          : factor * ptCollator.compare(a.val, b.val)
      ));

      const applyOrder = () => {
        for (const { row } of keyed) {
          if (typeof tbody.moveBefore === 'function') {
            tbody.moveBefore(row, null);
          } else {
            tbody.appendChild(row);
          }
        }
      };

      applyOrder();
      const dirPt = direction === 'ascending' ? 'crescente' : 'decrescente';
      announce(`Tabela ordenada por ${button.textContent.trim()}, ordem ${dirPt}, ${rows.length} linhas.`);
    }

    table.addEventListener('command', (event) => {
      if (event.command === '--sort' && event.source) sortBy(event.source);
    });

    if (!('commandForElement' in HTMLButtonElement.prototype)) {
      for (const button of table.tHead.querySelectorAll('button[command="--sort"]')) {
        button.addEventListener('click', () => sortBy(button));
      }
    }
  }

  // -------------------------------------------------------------------------
  // Renderização: VIEW 4 — FILA DE PROSPECÇÃO + DETALHE CONECTADO
  // -------------------------------------------------------------------------
  function renderFilaView(opts = {}) {
    renderSquadFilterPills('fila-squad-filters', true);

    const listEl = document.getElementById('fila-list');
    const detailEl = document.getElementById('fila-detail');
    if (!listEl || !detailEl) return;

    const filtrados = getFilteredResults();
    if (filtrados.length === 0) {
      listEl.innerHTML = `<li class="rounded-lg bg-surface p-gutter-md text-body-sm text-ink-muted">${state.job.active ? 'Aguardando primeiras lojas concluídas…' : 'Nenhuma loja na fila.'}</li>`;
      detailEl.className = 'rounded-lg bg-surface text-ink-primary p-gutter-xl flex flex-col gap-gutter-md';
      detailEl.innerHTML = `
        <h2 class="font-headline text-headline-md text-ink-primary">${state.job.active ? 'Processando lote ao vivo…' : 'Nenhuma loja selecionada'}</h2>
        <p class="text-body-md text-ink-secondary">${state.job.active ? 'Assim que a primeira loja finalizar, ela aparecerá aqui automaticamente.' : 'Envie um CSV ou analise uma URL para ver o Raio-X completo aqui.'}</p>
      `;
      return;
    }

    const prevKey = state.selectedKey;
    let selected = filtrados.find((r) => itemKey(r) === state.selectedKey);
    if (!selected) {
      selected = filtrados[0];
      state.selectedKey = itemKey(selected);
    }

    const prevScroll = listEl.scrollTop;
    listEl.innerHTML = filtrados.map((r) => {
      const k = itemKey(r);
      const isSel = k === state.selectedKey;
      const sm = getSquadMeta(r);
      const loja = displayStoreName(r);
      const dom = displayDomain(r);
      const ok = r.status === 'ok';
      const subLabel = ok ? `${squadBucket(r)} · ${dom}` : `${statusLabelPt(r.status)} · ${dom}`;
      const scoreText = ok && r.potencial !== undefined && r.potencial !== 'desconhecido' ? r.potencial : '–';

      if (isSel) {
        return `
          <li role="option" aria-selected="true">
            <button type="button" data-select-fila="${esc(k)}" class="w-full text-left rounded-lg lg:rounded-r-none ${sm.bg} px-gutter-md py-gutter-md lg:pr-gutter-xl lg:-mr-gutter-md flex items-center justify-between gap-gutter-sm">
              <div class="flex items-center gap-gutter-md min-w-0">
                <span class="w-8 h-8 rounded-full bg-surface text-ink-primary inline-flex items-center justify-center font-label text-label-md shrink-0">${esc(sm.letter)}</span>
                <div class="min-w-0">
                  <p class="text-label-lg text-ink-primary font-semibold truncate">${esc(loja)}</p>
                  <p class="text-body-sm text-ink-secondary truncate">${esc(subLabel)}</p>
                </div>
              </div>
              <span class="rounded-full bg-surface text-ink-primary px-gutter-md py-gutter-xs text-label-md tabular-nums shrink-0">${esc(scoreText)}</span>
            </button>
          </li>
        `;
      }

      return `
        <li role="option" aria-selected="false">
          <button type="button" data-select-fila="${esc(k)}" class="w-full text-left rounded-lg bg-surface-muted px-gutter-md py-gutter-md flex items-center justify-between gap-gutter-sm ${sm.hover} transition-colors duration-state-change">
            <div class="flex items-center gap-gutter-md min-w-0">
              <span class="w-8 h-8 rounded-full ${sm.bg} ${sm.text} inline-flex items-center justify-center font-label text-label-md shrink-0">${esc(sm.letter)}</span>
              <div class="min-w-0">
                <p class="text-label-lg text-ink-primary font-medium truncate">${esc(loja)}</p>
                <p class="text-body-sm text-ink-secondary truncate">${esc(subLabel)}</p>
              </div>
            </div>
            <span class="rounded-full bg-surface text-ink-primary px-gutter-md py-gutter-xs text-label-md tabular-nums shrink-0">${esc(scoreText)}</span>
          </button>
        </li>
      `;
    }).join('');
    listEl.scrollTop = prevScroll;

    listEl.querySelectorAll('[data-select-fila]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.selectedKey = btn.getAttribute('data-select-fila');
        renderFilaView();
      });
    });

    // Durante streaming SSE, não re-renderizar o painel de detalhe se o usuário já está lendo a mesma loja
    const keepDetail = opts.preserveDetail && prevKey === state.selectedKey && detailEl.dataset.renderedKey === state.selectedKey;
    if (!keepDetail) {
      renderFilaDetail(selected, detailEl);
      detailEl.dataset.renderedKey = state.selectedKey;
    }
  }

  function renderProofChips(chips, extraDetail = '') {
    const list = (chips || []).filter(Boolean);
    if (list.length === 0 && !extraDetail) return '';
    return list.map((ch) => {
      const linkHtml = ch.url
        ? `<a href="${esc(ch.url)}" target="_blank" rel="noopener noreferrer" class="underline underline-offset-4 text-ink-primary hover:text-ink-secondary">${esc(ch.url_curta || ch.nome)} ↗</a>`
        : '';
      const dtHtml = ch.data ? `<span class="text-ink-muted tabular-nums">· ${esc(ch.data)}</span>` : '';
      return `
        <details class="proof-chip">
          <summary class="inline-flex items-center rounded-full bg-surface-muted text-ink-secondary hover:bg-primary hover:text-on-primary px-2 py-0.5 font-label text-[11px] leading-4 transition-colors duration-state-change">
            ${esc(ch.nome)}
          </summary>
          <div class="proof-popover">
            ${extraDetail ? `<p class="text-ink-primary mb-1">${esc(extraDetail)}</p>` : ''}
            ${ch.trecho ? `<p class="italic text-ink-secondary">“${esc(ch.trecho)}”</p>` : ''}
            ${linkHtml || dtHtml ? `<p class="mt-1 flex flex-wrap items-center gap-1.5 text-[11.5px]">${linkHtml} ${dtHtml}</p>` : ''}
          </div>
        </details>
      `;
    }).join(' ');
  }

  async function renderFilaDetail(r, container) {
    const sm = getSquadMeta(r);
    const key = itemKey(r);
    container.className = `rounded-lg ${sm.bg} ${sm.text} p-gutter-lg xl:p-gutter-xl flex flex-col gap-gutter-lg`;

    let model = state.presentationCache.get(key);
    if (!model) {
      try {
        const params = new URLSearchParams({ id: String(r.id ?? ''), url_original: String(r.url_original ?? '') });
        const resp = await fetch(`/api/lead/apresentacao?${params.toString()}`);
        if (resp.ok) {
          model = await resp.json();
          state.presentationCache.set(key, model);
        }
      } catch (_) {}
    }

    // Se usuário trocou de loja enquanto o fetch estava em voo, ignora
    if (state.selectedKey !== key) return;
    if (!model) {
      container.innerHTML = `<p class="text-body-md text-ink-secondary">Não foi possível montar a visualização deste lead.</p>`;
      return;
    }

    const res = model.resumo;
    const idBadge = `id ${r.id ?? '—'} · #${r.posicao_fila ?? '—'} na fila`;
    const url = safeHttpUrl(res.url || clickableUrl(r));
    const dom = res.dominio || displayDomain(r);
    const rep = (r.reputacao && typeof r.reputacao === 'object') ? r.reputacao : {};
    const ra = rep.reclame_aqui || {};

    // =====================================================================
    // CASO 1: LEAD NÃO ANALISÁVEL (status != ok) — objetivo e em 1 frase
    // =====================================================================
    if (!model.analisavel) {
      const canManual = r.status === 'bloqueado' || r.status === 'fora_do_ar';
      const extrasHtml = (model.extras_externos || []).length > 0 ? `
        <div class="rounded-lg bg-surface p-gutter-lg flex flex-col gap-gutter-xs">
          <span class="text-label-sm uppercase tracking-[0.12em] text-ink-muted font-semibold">Dados externos coletados</span>
          ${model.extras_externos.map((x) => `<p class="text-body-md text-ink-primary">${esc(x)}</p>`).join('')}
        </div>
      ` : '';

      const manualHtml = canManual ? `
        <div class="rounded-lg bg-surface p-gutter-lg flex flex-col gap-gutter-md">
          <div>
            <h3 class="font-headline text-headline-sm text-ink-primary">Coleta manual assistida</h3>
            <p class="text-body-sm text-ink-secondary mt-1">
              Para analisar sem contornar o bloqueio: abra a loja pelo link acima, copie o texto visível (<kbd class="px-1.5 py-0.5 rounded bg-surface-muted text-label-sm">Cmd+A → Cmd+C</kbd>) e cole abaixo.
            </p>
          </div>
          <form id="manual-collect-form" class="flex flex-col gap-gutter-sm">
            <label for="manual-collect-text" class="visually-hidden">Texto ou HTML copiado do navegador</label>
            <textarea id="manual-collect-text" rows="5" placeholder="Cole aqui o texto visível (ou código-fonte HTML) da loja aberta no navegador…" class="w-full rounded-DEFAULT bg-cream-ground border border-border-subtle p-gutter-md text-body-sm text-ink-primary placeholder:text-ink-muted focus:ring-2 focus:ring-primary"></textarea>
            <div class="grid grid-cols-1 md:grid-cols-2 gap-gutter-sm">
              <label class="flex flex-col gap-1 text-label-sm text-ink-secondary">
                <span>Tipo de produto / segmento (opcional)</span>
                <input id="manual-segmento" type="text" placeholder="Ex.: Dermocosméticos, Moda feminina, Eletrônicos" class="rounded-DEFAULT bg-cream-ground border border-border-subtle px-gutter-md py-gutter-xs text-body-sm text-ink-primary focus:ring-2 focus:ring-primary">
              </label>
              <label class="flex flex-col gap-1 text-label-sm text-ink-secondary">
                <span>Categorias de produtos (opcional, separadas por vírgula)</span>
                <input id="manual-categorias" type="text" placeholder="Ex.: Skincare, Protetor solar, Hidratantes" class="rounded-DEFAULT bg-cream-ground border border-border-subtle px-gutter-md py-gutter-xs text-body-sm text-ink-primary focus:ring-2 focus:ring-primary">
              </label>
            </div>
            <div class="flex flex-wrap items-center justify-between gap-gutter-sm">
              <div class="flex items-center gap-gutter-md text-body-sm text-ink-secondary">
                <label class="inline-flex items-center gap-gutter-xs cursor-pointer">
                  <input id="manual-use-ia" type="checkbox" ${state.settings.usar_ia ? 'checked' : ''} class="rounded border-ink-subtle text-primary focus:ring-primary">
                  <span>Usar IA</span>
                </label>
                <label class="inline-flex items-center gap-gutter-xs cursor-pointer">
                  <input id="manual-use-ext" type="checkbox" ${state.settings.usar_externas ? 'checked' : ''} class="rounded border-ink-subtle text-primary focus:ring-primary">
                  <span>Fontes externas</span>
                </label>
              </div>
              <button id="manual-collect-submit" type="submit" class="rounded-full bg-primary text-on-primary px-gutter-lg py-gutter-xs font-label text-label-md hover:bg-ink-secondary transition-colors duration-state-change">
                Analisar texto colado e atualizar fila
              </button>
            </div>
            <p id="manual-collect-err" class="hidden text-body-sm text-risk-blocked"></p>
          </form>
        </div>
      ` : '';

      container.innerHTML = `
        <header class="flex flex-wrap items-start justify-between gap-gutter-md">
          <div class="flex flex-col gap-gutter-xs min-w-0">
            <div class="flex flex-wrap items-center gap-gutter-sm">
              ${url
                ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer" class="underline underline-offset-4 decoration-ink-primary/40 hover:decoration-ink-primary">
                     <h2 class="font-headline text-headline-lg text-ink-primary break-words">${esc(res.nome)} ↗</h2>
                   </a>`
                : `<h2 class="font-headline text-headline-lg text-ink-primary break-words">${esc(res.nome)}</h2>`}
              <span class="rounded-full bg-surface text-ink-primary px-gutter-md py-gutter-xs font-label text-label-sm">${esc(statusLabelPt(r.status))}</span>
            </div>
            <p class="text-body-sm text-ink-secondary break-all">${esc(dom)}</p>
          </div>
          <span class="inline-flex items-center rounded-full bg-surface text-ink-primary px-gutter-md py-gutter-xs font-label text-label-sm tabular-nums shrink-0">
            ${esc(idBadge)}
          </span>
        </header>

        <div class="rounded-lg bg-surface p-gutter-lg">
          <p class="text-body-md text-ink-primary">${esc(res.frase_resumo)}</p>
        </div>

        ${extrasHtml}
        ${manualHtml}

        <div class="flex flex-wrap items-center justify-between gap-gutter-sm border-t border-ink-primary/10 pt-gutter-md">
          <span class="text-label-sm text-ink-secondary">Entrada da planilha: <code class="bg-surface/75 px-1.5 py-0.5 rounded">${esc(r.url_original || '—')}</code></span>
          <button type="button" id="open-json-modal-btn" class="rounded-full bg-surface text-ink-primary px-gutter-md py-gutter-xs font-label text-label-sm hover:bg-primary hover:text-on-primary transition-colors duration-state-change">
            Ver JSON completo
          </button>
        </div>
      `;

      bindDetailInteractions(r, ra);
      return;
    }

    // =====================================================================
    // CASO 2: LEAD ANALISÁVEL — Cabeçalho 2 linhas + 3 Cards (Comercial, Suporte, Risco) + Rodapé
    // =====================================================================
    const m = res.metricas;
    const rm = riskMeta(r);
    const com = model.comercial;
    const sup = model.suporte;
    const ris = model.risco;
    const lims = model.limitacoes || [];
    const tec = model.detalhes_tecnicos || {};

    // Card COMERCIAL
    const comLinhasHtml = com.linhas.map((l) => `
      <div class="text-body-sm leading-relaxed">
        <strong class="font-semibold text-ink-primary">${esc(l.rotulo)}:</strong>
        <span class="text-ink-secondary">${esc(l.texto)}</span>
        ${renderProofChips(l.chips)}
      </div>
    `).join('');

    const topProdsHtml = com.top_produtos.length > 0
      ? com.top_produtos.map((p) => `
          <div class="rounded-DEFAULT bg-cream-ground px-gutter-md py-gutter-sm flex flex-col gap-0.5">
            <div class="text-body-sm">
              <strong class="font-semibold text-ink-primary">${esc(p.produto)}:</strong>
              <span class="text-ink-secondary">${esc(p.porque)}</span>
              ${renderProofChips(p.chips)}
            </div>
            ${p.limitacao ? `<p class="text-[11.5px] text-ink-muted">${esc(p.limitacao)}</p>` : ''}
          </div>
        `).join('')
      : `<p class="text-body-sm text-ink-muted">Nenhum produto com sinal de fit observado.</p>`;

    const allProdsExpander = com.todos_produtos.length > 0 ? `
      <details class="mt-gutter-xs">
        <summary class="cursor-pointer text-label-sm text-ink-secondary underline underline-offset-4 hover:text-ink-primary">
          Ver todos os ${com.todos_produtos.length} produtos
        </summary>
        <div class="mt-gutter-sm flex flex-col gap-gutter-xs">
          ${com.todos_produtos.map((p) => `
            <div class="rounded-DEFAULT bg-cream-ground px-gutter-sm py-gutter-xs text-body-sm">
              <div class="flex items-baseline justify-between gap-gutter-sm">
                <strong class="font-medium text-ink-primary">${esc(p.produto)}</strong>
                <span class="text-label-sm tabular-nums text-ink-muted shrink-0">${p.pontos} ${p.pontos === 1 ? 'ponto' : 'pontos'}</span>
              </div>
              <p class="text-[12px] text-ink-secondary">${esc(p.porque)}</p>
              ${p.limitacao ? `<p class="text-[11px] text-ink-muted">${esc(p.limitacao)}</p>` : ''}
            </div>
          `).join('')}
        </div>
      </details>
    ` : '';

    // Card SUPORTE
    const supLinhasHtml = sup.linhas.map((l) => `
      <div class="text-body-sm leading-relaxed flex flex-col gap-1">
        <div>
          <span class="inline-flex items-center rounded-full ${l.tipo === 'fato' ? 'bg-surface-muted text-ink-primary' : 'bg-lilac-tint text-ink-primary'} px-2 py-0.5 font-label text-[11px] mr-1">${l.tipo === 'fato' ? 'Fato' : 'Hipótese'}</span>
          <strong class="font-semibold text-ink-primary">${esc(l.rotulo)}:</strong>
          <span class="text-ink-secondary">${esc(l.texto)}</span>
          ${renderProofChips(l.chips)}
        </div>
      </div>
    `).join('');

    const supPontosHtml = sup.pontos_atencao.length > 0
      ? sup.pontos_atencao.map((pt) => `
          <li class="text-body-sm leading-relaxed">
            <span class="inline-flex items-center rounded-full ${pt.tipo === 'fato' ? 'bg-surface-muted text-ink-primary' : 'bg-lilac-tint text-ink-primary'} px-2 py-0.5 font-label text-[11px] mr-1">${pt.tipo === 'fato' ? 'Fato' : 'Hipótese'}</span>
            <strong class="font-medium text-ink-primary">${esc(pt.titulo)}:</strong>
            <span class="text-ink-secondary">${esc(pt.texto)}</span>
            ${renderProofChips(pt.chips, pt.detalhe)}
          </li>
        `).join('')
      : `<li class="text-body-sm text-ink-muted">Nenhum ponto crítico identificado.</li>`;

    // Card RISCO
    const risLinhasHtml = ris.linhas.map((l) => {
      const acoes = (Array.isArray(l.links_acao) && l.links_acao.length > 0)
        ? l.links_acao
        : (l.link_acao?.url ? [l.link_acao] : []);
      const acoesHtml = acoes.filter((a) => a && a.url).map((a) => `
        <a href="${esc(a.url)}" target="_blank" rel="noopener noreferrer" class="inline-flex items-center rounded-full bg-cream-ground border border-border-subtle px-2.5 py-0.5 text-[12px] font-medium text-ink-primary hover:bg-surface-muted transition-colors duration-state-change">
          ${esc(a.rotulo)}
        </a>
      `).join('');
      return `
        <div class="text-body-sm leading-relaxed flex flex-col gap-1">
          <div>
            <strong class="font-semibold text-ink-primary">${esc(l.rotulo)}:</strong>
            <span class="text-ink-secondary">${esc(l.texto)}</span>
            ${renderProofChips(l.chips)}
          </div>
          ${acoesHtml ? `<div class="flex flex-wrap items-center gap-gutter-xs pt-0.5">${acoesHtml}</div>` : ''}
          ${l.nota_pequena ? `<p class="text-[12px] text-ink-muted">${esc(l.nota_pequena)}</p>` : ''}
        </div>
      `;
    }).join('');

    const risAlertasHtml = ris.alertas.length > 0
      ? `<ul class="flex flex-col gap-gutter-xs">${ris.alertas.map((a) => `
          <li class="rounded-DEFAULT bg-cream-ground px-gutter-md py-gutter-sm text-body-sm text-ink-primary">
            ${esc(a.texto)} ${renderProofChips(a.chips)}
          </li>
        `).join('')}</ul>`
      : `<p class="text-body-sm text-ink-primary font-medium">Nenhum alerta.</p>`;

    const naoVerifHtml = (ris.nao_verificado || []).length > 0
      ? `<p class="text-[12px] text-ink-muted mt-1">O que não conseguimos verificar: ${esc(ris.nao_verificado.join(', '))}.</p>`
      : '';

    const raManualFormHtml = `
      <details class="mt-gutter-xs">
        <summary class="cursor-pointer text-label-sm text-ink-secondary underline underline-offset-4 hover:text-ink-primary">
          Registrar Reclame Aqui (conferência manual)
        </summary>
        <form id="ra-manual-form" class="mt-gutter-sm rounded-DEFAULT bg-cream-ground p-gutter-md flex flex-col gap-gutter-sm">
          <div class="grid grid-cols-2 gap-gutter-xs">
            <label class="flex flex-col gap-0.5 text-[11px] text-ink-secondary">
              <span>Resolvidas (%)</span>
              <input id="ra-in-resolvidas" type="number" step="0.1" min="0" max="100" value="${esc(ra.taxa_resolvidas_pct ?? '')}" placeholder="88.5" class="rounded-sm bg-surface border border-border-subtle px-2 py-1 text-body-sm text-ink-primary">
            </label>
            <label class="flex flex-col gap-0.5 text-[11px] text-ink-secondary">
              <span>Nota geral (0-10)</span>
              <input id="ra-in-nota" type="number" step="0.1" min="0" max="10" value="${esc(ra.nota_geral ?? '')}" placeholder="8.4" class="rounded-sm bg-surface border border-border-subtle px-2 py-1 text-body-sm text-ink-primary">
            </label>
            <label class="flex flex-col gap-0.5 text-[11px] text-ink-secondary">
              <span>Respondidas (%)</span>
              <input id="ra-in-respondidas" type="number" step="0.1" min="0" max="100" value="${esc(ra.taxa_respondidas_pct ?? '')}" placeholder="99.0" class="rounded-sm bg-surface border border-border-subtle px-2 py-1 text-body-sm text-ink-primary">
            </label>
            <label class="flex flex-col gap-0.5 text-[11px] text-ink-secondary">
              <span>Voltariam (%)</span>
              <input id="ra-in-voltaria" type="number" step="0.1" min="0" max="100" value="${esc(ra.voltaria_negocio_pct ?? '')}" placeholder="75.0" class="rounded-sm bg-surface border border-border-subtle px-2 py-1 text-body-sm text-ink-primary">
            </label>
          </div>
          <label class="flex flex-col gap-0.5 text-[11px] text-ink-secondary">
            <span>Ou cole o resumo copiado da página do Reclame Aqui (opcional)</span>
            <textarea id="ra-in-texto" rows="2" placeholder="Ex.: Nota 8.4/10 · 92% das reclamações resolvidas · 80% voltariam a fazer negócio" class="rounded-sm bg-surface border border-border-subtle px-2 py-1 text-body-sm text-ink-primary placeholder:text-ink-muted"></textarea>
          </label>
          <div class="flex flex-wrap items-center justify-between gap-gutter-xs">
            <select id="ra-in-classificacao" aria-label="Classificação Reclame Aqui" class="rounded-full bg-surface border border-border-subtle px-gutter-sm py-1 text-label-sm text-ink-primary">
              <option value="">Classificação…</option>
              ${['RA1000', 'ÓTIMO', 'BOM', 'REGULAR', 'RUIM', 'NÃO RECOMENDADA'].map((opt) => `<option value="${opt}" ${ra.classificacao === opt ? 'selected' : ''}>${opt}</option>`).join('')}
            </select>
            <button type="submit" id="ra-manual-submit" class="rounded-full bg-primary text-on-primary px-gutter-md py-1 font-label text-label-sm hover:bg-ink-secondary">
              Salvar
            </button>
          </div>
        </form>
      </details>
    `;

    // Detalhes técnicos (rodapé)
    const evsTab = tec.evidencias_tabela || [];
    const tecBlocks = [];
    if ((tec.citacoes_descartadas || []).length) {
      tecBlocks.push(`
        <div>
          <h4 class="font-label text-label-md text-ink-primary mb-1">Citações descartadas da IA</h4>
          <ul class="list-disc pl-5 text-body-sm text-ink-secondary space-y-1">
            ${tec.citacoes_descartadas.map((x) => `<li>${esc(x)}</li>`).join('')}
          </ul>
        </div>
      `);
    }
    if ((tec.paginas_nao_coletadas || []).length) {
      tecBlocks.push(`
        <div>
          <h4 class="font-label text-label-md text-ink-primary mb-1">Páginas extras não coletadas</h4>
          <ul class="list-disc pl-5 text-body-sm text-ink-secondary space-y-1">
            ${tec.paginas_nao_coletadas.map((p) => `<li>${p.url ? `<a href="${esc(p.url)}" target="_blank" rel="noopener noreferrer" class="underline">${esc(p.url_curta)} ↗</a> — ` : ''}${esc(p.motivo)}</li>`).join('')}
          </ul>
        </div>
      `);
    }
    if ((tec.criterios_fora_nota || []).length) {
      tecBlocks.push(`
        <div>
          <h4 class="font-label text-label-md text-ink-primary mb-1">Critérios sem dado (fora da nota)</h4>
          <ul class="list-disc pl-5 text-body-sm text-ink-secondary space-y-1">
            ${tec.criterios_fora_nota.map((x) => `<li>${esc(x)}</li>`).join('')}
          </ul>
        </div>
      `);
    }
    if ((tec.criterios_tabela || []).length) {
      tecBlocks.push(`
        <details>
          <summary class="cursor-pointer font-label text-label-md text-ink-primary hover:underline underline-offset-4">
            Notas por critério (0–5)
          </summary>
          <div class="mt-2 overflow-x-auto">
            <table class="w-full text-left text-body-sm border-collapse">
              <thead>
                <tr class="border-b border-border-subtle text-ink-muted text-label-sm">
                  <th scope="col" class="py-1.5 pr-3">Bloco</th>
                  <th scope="col" class="py-1.5 px-3">Critério</th>
                  <th scope="col" class="py-1.5 px-3">Nível</th>
                  <th scope="col" class="py-1.5 pl-3">Motivo</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-border-subtle">
                ${tec.criterios_tabela.map((row) => `
                  <tr>
                    <td class="py-1.5 pr-3 text-ink-muted">${esc(row.bloco)}</td>
                    <td class="py-1.5 px-3 font-medium text-ink-primary">${esc(row.criterio)}</td>
                    <td class="py-1.5 px-3 tabular-nums font-semibold text-ink-primary">${esc(row.nivel)}</td>
                    <td class="py-1.5 pl-3 text-ink-secondary">${esc(row.motivo)}</td>
                  </tr>
                `).join('')}
              </tbody>
            </table>
          </div>
        </details>
      `);
    }
    if (evsTab.length) {
      tecBlocks.push(`
        <details>
          <summary class="cursor-pointer font-label text-label-md text-ink-primary hover:underline underline-offset-4">
            Ver todas as ${evsTab.length} evidências
          </summary>
          <div class="mt-2 overflow-x-auto">
            <table class="w-full text-left text-body-sm border-collapse">
              <thead>
                <tr class="border-b border-border-subtle text-ink-muted text-label-sm">
                  <th scope="col" class="py-1.5 pr-3">Fonte</th>
                  <th scope="col" class="py-1.5 px-3">Trecho</th>
                  <th scope="col" class="py-1.5 px-3">Link</th>
                  <th scope="col" class="py-1.5 pl-3">Data</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-border-subtle">
                ${evsTab.map((ev) => `
                  <tr>
                    <td class="py-1.5 pr-3 font-medium text-ink-primary whitespace-nowrap">${esc(ev.nome)}</td>
                    <td class="py-1.5 px-3 text-ink-secondary">${esc(ev.trecho)}</td>
                    <td class="py-1.5 px-3 whitespace-nowrap">${ev.url ? `<a href="${esc(ev.url)}" target="_blank" rel="noopener noreferrer" class="underline underline-offset-4 text-ink-primary">${esc(ev.url_curta || 'abrir')} ↗</a>` : '—'}</td>
                    <td class="py-1.5 pl-3 tabular-nums text-ink-muted whitespace-nowrap">${esc(ev.data || '—')}</td>
                  </tr>
                `).join('')}
              </tbody>
            </table>
          </div>
        </details>
      `);
    }

    container.innerHTML = `
      <!-- Cabeçalho (resumo em 2 linhas + 3 números grandes) -->
      <header class="flex flex-col gap-gutter-md">
        <div class="flex flex-wrap items-start justify-between gap-gutter-md">
          <div class="flex flex-col gap-gutter-xs min-w-0 max-w-3xl">
            <div class="flex flex-wrap items-baseline gap-gutter-sm">
              ${url
                ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer" class="inline-flex items-center gap-gutter-xs underline underline-offset-4 decoration-ink-primary/40 hover:decoration-ink-primary">
                     <h2 class="font-headline text-headline-lg text-ink-primary break-words">${esc(res.nome)} ↗</h2>
                   </a>`
                : `<h2 class="font-headline text-headline-lg text-ink-primary break-words">${esc(res.nome)}</h2>`}
              <span class="text-body-sm text-ink-secondary">${esc(dom)}</span>
            </div>
            <p class="text-body-md text-ink-primary text-pretty">${esc(res.linha1)}</p>
            <p class="text-body-sm font-medium text-ink-secondary">${esc(res.linha2)}</p>
            ${Array.isArray(res.categorias) && res.categorias.length > 0 ? `
              <div class="flex flex-wrap items-center gap-1.5 pt-1" aria-label="Categorias de produtos">
                ${res.categorias.slice(0, 8).map((c) => `<span class="inline-flex items-center rounded-full bg-surface/80 text-ink-primary px-gutter-sm py-0.5 font-label text-label-sm">${esc(c)}</span>`).join('')}
              </div>
            ` : ''}
          </div>
          <span class="inline-flex items-center rounded-full bg-surface text-ink-primary px-gutter-md py-gutter-xs font-label text-label-sm tabular-nums shrink-0">
            ${esc(idBadge)}
          </span>
        </div>

        <!-- 3 números grandes -->
        <div class="grid grid-cols-1 sm:grid-cols-3 gap-gutter-md pt-gutter-xs">
          <div class="flex flex-col gap-gutter-xs">
            <span class="font-headline text-headline-lg text-ink-primary tabular-nums">${esc(m.potencial)}</span>
            <span class="text-body-sm text-ink-secondary">Potencial${m.quadrante ? ` · Quadrante ${esc(m.quadrante)}` : ''}</span>
          </div>
          <div class="flex flex-col gap-gutter-xs">
            <span class="font-headline text-headline-lg text-ink-primary tabular-nums">${esc(m.risco)}</span>
            <span class="text-body-sm text-ink-secondary inline-flex items-center gap-gutter-xs">
              <span class="w-2 h-2 rounded-full ${rm.dot} shrink-0" aria-hidden="true"></span>
              <span>${esc(m.risco_texto.charAt(0).toUpperCase() + m.risco_texto.slice(1))}</span>
            </span>
          </div>
          <div class="flex flex-col gap-gutter-xs">
            <span class="font-headline text-headline-lg text-ink-primary">${esc(m.confianca)}</span>
            <span class="text-body-sm text-ink-secondary tabular-nums">Confiança · cobertura ${esc(m.cobertura_pct)}%</span>
          </div>
        </div>
      </header>

      <!-- 3 Cards lado a lado no desktop: COMERCIAL · SUPORTE · RISCO -->
      <div class="grid grid-cols-1 xl:grid-cols-3 gap-gutter-md items-start">

        <!-- CARD 1: COMERCIAL -->
        <article class="bg-surface text-ink-primary rounded-lg p-gutter-lg flex flex-col gap-gutter-md">
          <div class="flex flex-col gap-gutter-xs">
            <span class="text-[11px] uppercase tracking-[0.14em] text-ink-muted font-semibold">${esc(com.lente)}</span>
            <h3 class="font-headline text-headline-md text-ink-primary">${esc(com.pergunta)}</h3>
            <p class="text-body-md font-medium text-ink-primary">${esc(com.veredito)}</p>
          </div>

          <div class="flex flex-col gap-gutter-sm border-t border-border-subtle pt-gutter-md">
            ${comLinhasHtml}
          </div>

          <div class="flex flex-col gap-gutter-sm border-t border-border-subtle pt-gutter-md">
            <h4 class="font-label text-label-md text-ink-primary">Produtos Appmax com mais fit</h4>
            <div class="flex flex-col gap-gutter-xs">${topProdsHtml}</div>
            ${allProdsExpander}
          </div>

          <div class="border-t border-border-subtle pt-gutter-md text-body-sm leading-relaxed">
            <strong class="font-semibold text-ink-primary">Squad sugerido:</strong>
            <span class="text-ink-secondary">${esc(com.squad.texto)}</span>
            ${renderProofChips(com.squad.chips)}
          </div>
        </article>

        <!-- CARD 2: SUPORTE -->
        <article class="bg-surface text-ink-primary rounded-lg p-gutter-lg flex flex-col gap-gutter-md">
          <div class="flex flex-col gap-gutter-xs">
            <span class="text-[11px] uppercase tracking-[0.14em] text-ink-muted font-semibold">${esc(sup.lente)}</span>
            <h3 class="font-headline text-headline-md text-ink-primary">${esc(sup.pergunta)}</h3>
          </div>

          <div class="flex flex-col gap-gutter-sm border-t border-border-subtle pt-gutter-md">
            ${supLinhasHtml}
          </div>

          <div class="flex flex-col gap-gutter-sm border-t border-border-subtle pt-gutter-md">
            <h4 class="font-label text-label-md text-ink-primary">Gera: pontos de atenção</h4>
            <ul class="flex flex-col gap-gutter-sm">${supPontosHtml}</ul>
          </div>
        </article>

        <!-- CARD 3: RISCO -->
        <article class="bg-surface text-ink-primary rounded-lg p-gutter-lg flex flex-col gap-gutter-md">
          <div class="flex flex-col gap-gutter-xs">
            <span class="text-[11px] uppercase tracking-[0.14em] text-ink-muted font-semibold">${esc(ris.lente)}</span>
            <h3 class="font-headline text-headline-md text-ink-primary">${esc(ris.pergunta)}</h3>
            <p class="text-body-md font-medium text-ink-primary">${esc(ris.veredito)}</p>
          </div>

          <div class="flex flex-col gap-gutter-sm border-t border-border-subtle pt-gutter-md">
            ${risLinhasHtml}
            ${raManualFormHtml}
          </div>

          <div class="flex flex-col gap-gutter-xs border-t border-border-subtle pt-gutter-md">
            <h4 class="font-label text-label-md text-ink-primary">Gera: alertas com a prova</h4>
            ${risAlertasHtml}
            ${naoVerifHtml}
          </div>
        </article>
      </div>

      ${model.notas_adicionais ? `
        <div class="rounded-lg bg-surface text-ink-primary p-gutter-lg flex flex-col gap-gutter-xs">
          <div class="flex items-center justify-between gap-gutter-sm">
            <span class="text-[11px] uppercase tracking-[0.14em] text-ink-muted font-semibold">Informações adicionadas pelo analista</span>
            <span class="rounded-full bg-lilac-tint text-ink-primary px-2.5 py-0.5 text-[11px] font-medium">Revisão manual</span>
          </div>
          <p class="text-body-sm text-ink-primary whitespace-pre-line">${esc(model.notas_adicionais)}</p>
        </div>
      ` : ''}

      <!-- Painel editável: permite editar informações extraídas e adicionar mais dados após revisão manual -->
      ${(() => {
        const sr = r.sinais_resumo || {};
        const pr = sr.precos || {};
        const meiosSet = new Set(sr.meios_pagamento || []);
        const catR = (sr.categoria_risco && typeof sr.categoria_risco === 'object') ? (sr.categoria_risco.valor || '') : '';
        const shouldOpen = state.autoOpenEditKey === itemKey(r);
        if (shouldOpen) state.autoOpenEditKey = null;
        return `
          <details id="edit-lead-panel" ${shouldOpen ? 'open' : ''} class="rounded-lg bg-surface text-ink-primary p-gutter-lg">
            <summary class="cursor-pointer font-headline text-headline-sm text-ink-primary flex items-center justify-between gap-gutter-sm">
              <span>Editar informações extraídas e adicionar mais dados</span>
              <span class="text-label-sm font-body text-ink-muted">${model.editado_manualmente ? 'Editado pelo analista' : 'Revisão manual'}</span>
            </summary>
            <form id="edit-lead-form" class="mt-gutter-md pt-gutter-md border-t border-border-subtle flex flex-col gap-gutter-md">
              <div class="grid grid-cols-1 md:grid-cols-2 gap-gutter-sm">
                <label class="flex flex-col gap-1 text-label-sm text-ink-secondary">
                  <span>Nome da loja</span>
                  <input id="ed-nome" type="text" value="${esc(res.nome || '')}" class="rounded-DEFAULT bg-cream-ground border border-border-subtle px-gutter-md py-gutter-xs text-body-sm text-ink-primary focus:ring-2 focus:ring-primary">
                </label>
                <label class="flex flex-col gap-1 text-label-sm text-ink-secondary">
                  <span>Tipo de produto / segmento</span>
                  <input id="ed-segmento" type="text" value="${esc(r.segmento && r.segmento !== 'desconhecido' ? r.segmento : '')}" placeholder="Ex.: Dermocosméticos, Moda feminina, Eletrônicos" class="rounded-DEFAULT bg-cream-ground border border-border-subtle px-gutter-md py-gutter-xs text-body-sm text-ink-primary focus:ring-2 focus:ring-primary">
                </label>
                <label class="flex flex-col gap-1 text-label-sm text-ink-secondary md:col-span-2">
                  <span>Categorias de produtos que a loja vende (separadas por vírgula)</span>
                  <input id="ed-categorias" type="text" value="${esc(Array.isArray(sr.categorias) ? sr.categorias.join(', ') : '')}" placeholder="Ex.: Skincare, Protetor solar, Hidratantes, Maquiagem" class="rounded-DEFAULT bg-cream-ground border border-border-subtle px-gutter-md py-gutter-xs text-body-sm text-ink-primary focus:ring-2 focus:ring-primary">
                </label>
                <label class="flex flex-col gap-1 text-label-sm text-ink-secondary">
                  <span>Público-alvo</span>
                  <input id="ed-publico" type="text" value="${esc(sr.publico_alvo && sr.publico_alvo !== 'desconhecido' ? sr.publico_alvo : '')}" placeholder="Ex.: Mulheres 25-45 anos, atletas" class="rounded-DEFAULT bg-cream-ground border border-border-subtle px-gutter-md py-gutter-xs text-body-sm text-ink-primary focus:ring-2 focus:ring-primary">
                </label>
                <label class="flex flex-col gap-1 text-label-sm text-ink-secondary">
                  <span>Plataforma de e-commerce</span>
                  <input id="ed-plataforma" type="text" value="${esc(sr.plataforma || '')}" placeholder="Ex.: Shopify, VTEX, Nuvemshop, Própria" class="rounded-DEFAULT bg-cream-ground border border-border-subtle px-gutter-md py-gutter-xs text-body-sm text-ink-primary focus:ring-2 focus:ring-primary">
                </label>
                <label class="flex flex-col gap-1 text-label-sm text-ink-secondary">
                  <span>CNPJ (consulta BrasilAPI automaticamente)</span>
                  <input id="ed-cnpj" type="text" value="${esc(sr.cnpj || '')}" placeholder="00.000.000/0001-00" class="rounded-DEFAULT bg-cream-ground border border-border-subtle px-gutter-md py-gutter-xs text-body-sm text-ink-primary focus:ring-2 focus:ring-primary">
                </label>
                <label class="flex flex-col gap-1 text-label-sm text-ink-secondary">
                  <span>Enquadramento na política de produtos</span>
                  <select id="ed-cat-risco" class="rounded-DEFAULT bg-cream-ground border border-border-subtle px-gutter-md py-gutter-xs text-body-sm text-ink-primary focus:ring-2 focus:ring-primary">
                    <option value="">Manter atual</option>
                    <option value="permitido" ${catR === 'permitido' ? 'selected' : ''}>Permitido</option>
                    <option value="zona_cinzenta" ${catR === 'zona_cinzenta' ? 'selected' : ''}>Zona cinzenta (revisão humana)</option>
                    <option value="restrito" ${catR === 'restrito' ? 'selected' : ''}>Restrito (análise prévia)</option>
                    <option value="proibido" ${catR === 'proibido' ? 'selected' : ''}>Proibido (bloqueado)</option>
                  </select>
                </label>
              </div>

              <div class="grid grid-cols-1 sm:grid-cols-3 gap-gutter-sm">
                <label class="flex flex-col gap-1 text-label-sm text-ink-secondary">
                  <span>Preço mínimo (R$)</span>
                  <input id="ed-pmin" type="number" step="0.01" min="0" value="${esc(pr.min ?? '')}" placeholder="49.90" class="rounded-DEFAULT bg-cream-ground border border-border-subtle px-gutter-md py-gutter-xs text-body-sm text-ink-primary focus:ring-2 focus:ring-primary">
                </label>
                <label class="flex flex-col gap-1 text-label-sm text-ink-secondary">
                  <span>Preço máximo (R$)</span>
                  <input id="ed-pmax" type="number" step="0.01" min="0" value="${esc(pr.max ?? '')}" placeholder="399.90" class="rounded-DEFAULT bg-cream-ground border border-border-subtle px-gutter-md py-gutter-xs text-body-sm text-ink-primary focus:ring-2 focus:ring-primary">
                </label>
                <label class="flex flex-col gap-1 text-label-sm text-ink-secondary">
                  <span>Parcelamento máx. (x)</span>
                  <input id="ed-parc" type="number" min="1" max="24" value="${esc(sr.parcelamento_max ?? '')}" placeholder="12" class="rounded-DEFAULT bg-cream-ground border border-border-subtle px-gutter-md py-gutter-xs text-body-sm text-ink-primary focus:ring-2 focus:ring-primary">
                </label>
              </div>

              <div class="flex flex-wrap items-center gap-gutter-md text-body-sm text-ink-primary pt-1">
                <span class="text-label-sm text-ink-muted">Pagamentos:</span>
                <label class="inline-flex items-center gap-1.5 cursor-pointer"><input id="ed-pag-cartao" type="checkbox" ${meiosSet.has('cartao') ? 'checked' : ''} class="rounded border-ink-subtle text-primary"><span>Cartão</span></label>
                <label class="inline-flex items-center gap-1.5 cursor-pointer"><input id="ed-pag-pix" type="checkbox" ${meiosSet.has('pix') ? 'checked' : ''} class="rounded border-ink-subtle text-primary"><span>Pix</span></label>
                <label class="inline-flex items-center gap-1.5 cursor-pointer"><input id="ed-pag-boleto" type="checkbox" ${meiosSet.has('boleto') ? 'checked' : ''} class="rounded border-ink-subtle text-primary"><span>Boleto</span></label>
                <span class="text-label-sm text-ink-muted ml-2">Operação:</span>
                <label class="inline-flex items-center gap-1.5 cursor-pointer"><input id="ed-marketplace" type="checkbox" ${sr.marketplace ? 'checked' : ''} class="rounded border-ink-subtle text-primary"><span>É marketplace</span></label>
                <label class="inline-flex items-center gap-1.5 cursor-pointer"><input id="ed-lojas-fisicas" type="checkbox" ${sr.lojas_fisicas ? 'checked' : ''} class="rounded border-ink-subtle text-primary"><span>Lojas físicas</span></label>
                <label class="inline-flex items-center gap-1.5 cursor-pointer"><input id="ed-planos" type="checkbox" ${sr.planos_clube ? 'checked' : ''} class="rounded border-ink-subtle text-primary"><span>Planos / assinatura</span></label>
              </div>

              <label class="flex flex-col gap-1 text-label-sm text-ink-secondary">
                <span>Adicionar mais informações / observações do analista</span>
                <textarea id="ed-notas" rows="3" placeholder="Ex.: Vende também no Mercado Livre; CNPJ confirmado no rodapé da página de trocas; catálogo tem itens de terceiros." class="rounded-DEFAULT bg-cream-ground border border-border-subtle p-gutter-md text-body-sm text-ink-primary placeholder:text-ink-muted focus:ring-2 focus:ring-primary">${esc(model.notas_adicionais || '')}</textarea>
              </label>

              <label class="flex flex-col gap-1 text-label-sm text-ink-secondary">
                <span>Colar texto extra de outra página do site (opcional — extrai CNPJ, preços e pagamentos automaticamente)</span>
                <textarea id="ed-texto-extra" rows="2" placeholder="Cole aqui texto adicional de uma página de produto, rodapé ou política…" class="rounded-DEFAULT bg-cream-ground border border-border-subtle p-gutter-md text-body-sm text-ink-primary placeholder:text-ink-muted focus:ring-2 focus:ring-primary"></textarea>
              </label>

              <div class="flex flex-wrap items-center justify-between gap-gutter-sm">
                <p id="ed-lead-err" class="hidden text-body-sm text-risk-blocked"></p>
                <button id="ed-lead-submit" type="submit" class="ml-auto rounded-full bg-primary text-on-primary px-gutter-lg py-gutter-xs font-label text-label-md hover:bg-ink-secondary transition-colors duration-state-change">
                  Salvar alterações e recalcular
                </button>
              </div>
            </form>
          </details>
        `;
      })()}

      <!-- Rodapé: Limitações em linguagem simples + Expander Detalhes técnicos -->
      <footer class="rounded-lg bg-surface/90 text-ink-primary p-gutter-lg flex flex-col gap-gutter-md">
        <div>
          <h4 class="font-label text-label-md text-ink-primary mb-gutter-xs">Limitações</h4>
          ${lims.length > 0
            ? `<ul class="list-disc pl-5 text-body-sm text-ink-secondary space-y-1">${lims.map((l) => `<li>${esc(l)}</li>`).join('')}</ul>`
            : `<p class="text-body-sm text-ink-muted">Nenhuma limitação relevante registrada.</p>`}
        </div>

        <details class="border-t border-border-subtle pt-gutter-md">
          <summary class="cursor-pointer font-label text-label-md text-ink-secondary hover:text-ink-primary">
            Detalhes técnicos (${evsTab.length} evidências${tec.modelo_ia ? ` · ${esc(tec.modelo_ia)}` : ''})
          </summary>
          <div class="mt-gutter-md flex flex-col gap-gutter-md">
            ${tecBlocks.join('')}
            <div class="flex flex-wrap items-center justify-between gap-gutter-sm pt-gutter-sm border-t border-border-subtle">
              <span class="text-label-sm text-ink-muted">URL na planilha: <code class="bg-cream-ground px-1.5 py-0.5 rounded">${esc(r.url_original || '—')}</code></span>
              <button type="button" id="open-json-modal-btn" class="rounded-full bg-surface-muted text-ink-primary px-gutter-md py-gutter-xs font-label text-label-sm hover:bg-primary hover:text-on-primary transition-colors duration-state-change">
                Ver JSON completo
              </button>
            </div>
          </div>
        </details>
      </footer>
    `;

    bindDetailInteractions(r, ra);
  }

  function bindDetailInteractions(r, ra) {
    // Bind modal JSON
    const jsonBtn = document.getElementById('open-json-modal-btn');
    if (jsonBtn) {
      jsonBtn.addEventListener('click', () => openJsonDialog(r));
    }

    // Bind formulário manual do Reclame Aqui
    const raForm = document.getElementById('ra-manual-form');
    if (raForm) {
      raForm.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const btn = document.getElementById('ra-manual-submit');
        btn.disabled = true;
        btn.textContent = 'Salvando…';
        try {
          const resp = await fetch('/api/reclame-aqui/manual', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              id: r.id,
              url_original: r.url_original,
              url: ra?.url || '',
              taxa_resolvidas_pct: document.getElementById('ra-in-resolvidas').value,
              nota_geral: document.getElementById('ra-in-nota').value,
              taxa_respondidas_pct: document.getElementById('ra-in-respondidas').value,
              voltaria_negocio_pct: document.getElementById('ra-in-voltaria').value,
              classificacao: document.getElementById('ra-in-classificacao').value,
              texto_colado: document.getElementById('ra-in-texto')?.value || '',
            }),
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || 'Erro ao salvar Reclame Aqui.');
          state.presentationCache.clear();
          state.results = data.results;
          state.summary = data.summary;
          state.selectedKey = itemKey(data.item);
          showToast(`Reclame Aqui salvo e risco recalculado para ${displayStoreName(data.item)}.`, 'ok');
          renderCurrentView();
        } catch (err) {
          showToast(err.message || 'Erro ao salvar métricas.', 'error');
          btn.disabled = false;
          btn.textContent = 'Salvar';
        }
      });
    }

    // Bind coleta manual assistida
    const manualForm = document.getElementById('manual-collect-form');
    if (manualForm) {
      manualForm.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const txt = document.getElementById('manual-collect-text').value.trim();
        const errEl = document.getElementById('manual-collect-err');
        const submitBtn = document.getElementById('manual-collect-submit');
        if (txt.length < 40) {
          errEl.textContent = 'Cole pelo menos 40 caracteres do conteúdo visível da página.';
          errEl.classList.remove('hidden');
          return;
        }
        errEl.classList.add('hidden');
        submitBtn.disabled = true;
        submitBtn.textContent = 'Analisando conteúdo colado…';
        try {
          const resp = await fetch('/api/analyze/manual', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              id: r.id,
              url_original: r.url_original,
              conteudo_manual: txt,
              segmento: document.getElementById('manual-segmento')?.value || '',
              categorias: document.getElementById('manual-categorias')?.value || '',
              usar_ia: document.getElementById('manual-use-ia').checked,
              usar_externas: document.getElementById('manual-use-ext').checked,
            }),
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || 'Falha na análise manual.');
          state.presentationCache.clear();
          state.rankingPotencial = null;
          state.ranking = null;
          state.results = data.results;
          state.summary = data.summary;
          state.selectedKey = itemKey(data.item);
          state.autoOpenEditKey = itemKey(data.item);
          showToast(`Análise manual concluída para ${displayStoreName(data.item)}. Você pode editar ou adicionar mais dados abaixo.`, 'ok');
          renderCurrentView();
        } catch (err) {
          errEl.textContent = err.message || 'Erro ao analisar o conteúdo.';
          errEl.classList.remove('hidden');
          submitBtn.disabled = false;
          submitBtn.textContent = 'Analisar texto colado e atualizar fila';
        }
      });
    }

    // Bind edição manual do card já gerado
    const editForm = document.getElementById('edit-lead-form');
    if (editForm) {
      editForm.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const errEl = document.getElementById('ed-lead-err');
        const submitBtn = document.getElementById('ed-lead-submit');
        errEl?.classList.add('hidden');
        submitBtn.disabled = true;
        submitBtn.textContent = 'Salvando e recalculando…';
        try {
          const meios = [];
          if (document.getElementById('ed-pag-cartao')?.checked) meios.push('cartao');
          if (document.getElementById('ed-pag-pix')?.checked) meios.push('pix');
          if (document.getElementById('ed-pag-boleto')?.checked) meios.push('boleto');

          const payload = {
            id: r.id,
            url_original: r.url_original,
            nome_loja: document.getElementById('ed-nome')?.value || '',
            segmento: document.getElementById('ed-segmento')?.value || '',
            categorias: document.getElementById('ed-categorias')?.value || '',
            publico_alvo: document.getElementById('ed-publico')?.value || '',
            plataforma: document.getElementById('ed-plataforma')?.value || '',
            cnpj: document.getElementById('ed-cnpj')?.value || '',
            categoria_risco: document.getElementById('ed-cat-risco')?.value || '',
            preco_min: document.getElementById('ed-pmin')?.value || '',
            preco_max: document.getElementById('ed-pmax')?.value || '',
            parcelamento_max: document.getElementById('ed-parc')?.value || '',
            meios_pagamento: meios,
            marketplace: Boolean(document.getElementById('ed-marketplace')?.checked),
            lojas_fisicas: Boolean(document.getElementById('ed-lojas-fisicas')?.checked),
            tem_planos_ou_clube: Boolean(document.getElementById('ed-planos')?.checked),
            notas_adicionais: document.getElementById('ed-notas')?.value || '',
            texto_extra_site: document.getElementById('ed-texto-extra')?.value || '',
          };

          const resp = await fetch('/api/lead/editar', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || 'Erro ao salvar alterações.');
          state.presentationCache.clear();
          state.rankingPotencial = null;
          state.ranking = null;
          state.results = data.results;
          state.summary = data.summary;
          state.selectedKey = itemKey(data.item);
          showToast(`Informações salvas e notas recalculadas para ${displayStoreName(data.item)}.`, 'ok');
          renderCurrentView();
        } catch (err) {
          if (errEl) {
            errEl.textContent = err.message || 'Erro ao salvar alterações.';
            errEl.classList.remove('hidden');
          }
          submitBtn.disabled = false;
          submitBtn.textContent = 'Salvar alterações e recalcular';
        }
      });
    }
  }

  // -------------------------------------------------------------------------
  // Modal nativo JSON
  // -------------------------------------------------------------------------
  function openJsonDialog(record) {
    const dlg = document.getElementById('json-dialog');
    const title = document.getElementById('json-dialog-title');
    const code = document.getElementById('json-dialog-code');
    if (!dlg || !code) return;
    title.textContent = `JSON completo — ${displayStoreName(record)} (id ${record.id})`;
    code.textContent = JSON.stringify(record, null, 2);
    dlg.showModal();
  }

  // -------------------------------------------------------------------------
  // Renderização: VIEW 2B — RANKING DE POTENCIAL (Pódio + Lista)
  // -------------------------------------------------------------------------
  function confidenceTextPt(conf) {
    const map = { alta: 'Confiança alta', media: 'Confiança média', baixa: 'Confiança baixa' };
    return map[String(conf || '').toLowerCase()] || 'Confiança não avaliada';
  }

  async function loadRankingPotencial() {
    try {
      const resp = await fetch('/api/ranking-potencial');
      if (!resp.ok) return;
      state.rankingPotencial = await resp.json();
      if (state.view === 'ranking-potencial') renderRankingPotencialView();
    } catch (_) {}
  }

  function buildRankingPotencialLocal() {
    // Fallback imediato usando state.results caso a chamada ainda esteja em trânsito ou durante SSE ao vivo
    const okList = (state.results || []).filter((r) => r.status === 'ok');
    const naoAnalisaveis = (state.results || []).length - okList.length;
    const bySquad = { Enterprise: 0, Growth: 0, Digital: 0, 'Long tail': 0 };
    okList.forEach((r) => {
      const b = squadBucket(r);
      if (b in bySquad) bySquad[b] += 1;
    });
    const sorted = [...okList].sort((a, b) => {
      const pa = typeof a.potencial === 'number' ? a.potencial : -1;
      const pb = typeof b.potencial === 'number' ? b.potencial : -1;
      if (pb !== pa) return pb - pa;
      const ra = typeof a.risco === 'number' ? a.risco : 999;
      const rb = typeof b.risco === 'number' ? b.risco : 999;
      if (ra !== rb) return ra - rb;
      const ca = Number(a.cobertura || 0);
      const cb = Number(b.cobertura || 0);
      if (cb !== ca) return cb - ca;
      return (parseInt(a.id, 10) || 999999) - (parseInt(b.id, 10) || 999999);
    });
    return {
      total_analisaveis: okList.length,
      total_nao_analisaveis: naoAnalisaveis,
      total_bloqueadas: okList.filter((r) => r.nivel_risco === 'bloqueado').length,
      by_squad: bySquad,
      leads: sorted.map((r, i) => ({
        posicao_potencial: i + 1,
        posicao_fila: r.posicao_fila,
        id: r.id,
        nome_loja: displayStoreName(r),
        dominio: r.dominio || '',
        url_original: r.url_original || '',
        url_normalizada: r.url_normalizada || '',
        url_clicavel: clickableUrl(r),
        squad: squadBucket(r),
        potencial: r.potencial,
        risco: r.risco,
        nivel_risco: r.nivel_risco || 'ok',
        bloqueada: r.nivel_risco === 'bloqueado',
        confianca: r.confianca || 'baixa',
        cobertura: r.cobertura || 0,
        segmento: r.segmento || '',
      })),
    };
  }

  function renderRankingPotencialView() {
    const data = (state.rankingPotencial && !state.job.active)
      ? state.rankingPotencial
      : buildRankingPotencialLocal();

    const subEl = document.getElementById('ranking-pot-subtitle');
    const filtersEl = document.getElementById('ranking-pot-squad-filters');
    const podiumEl = document.getElementById('ranking-pot-podium');
    const listWrapEl = document.getElementById('ranking-pot-list-wrap');
    const listEl = document.getElementById('ranking-pot-list');
    if (!podiumEl || !listEl) return;

    const totalOk = data.total_analisaveis || 0;
    const totalNao = data.total_nao_analisaveis || 0;
    if (subEl) {
      subEl.innerHTML = `<strong class="font-semibold text-ink-primary tabular-nums">${totalOk} ${totalOk === 1 ? 'loja analisável' : 'lojas analisáveis'}</strong>, da maior para a menor nota de potencial. `
        + `As ${totalNao} não analisáveis ficam fora; bloqueadas aparecem marcadas.`;
    }

    // Filtros por squad
    if (filtersEl) {
      const sqItems = [
        { key: 'all', label: 'Todos os squads', dot: null },
        { key: 'Enterprise', label: 'Enterprise', dot: 'bg-squad-enterprise' },
        { key: 'Growth', label: 'Growth', dot: 'bg-squad-growth' },
        { key: 'Digital', label: 'Digital', dot: 'bg-squad-digital' },
        { key: 'Long tail', label: 'Long tail', dot: 'bg-squad-longtail' },
      ];
      filtersEl.innerHTML = sqItems.map((it) => {
        const active = state.rankingPotSquad === it.key;
        const cls = active
          ? 'bg-primary text-on-primary'
          : 'bg-surface text-ink-primary hover:bg-surface-muted';
        const dotHtml = it.dot ? `<span class="w-2 h-2 rounded-full ${it.dot}" aria-hidden="true"></span>` : '';
        return `
          <button type="button" data-rpot-squad="${esc(it.key)}" aria-pressed="${active ? 'true' : 'false'}"
            class="inline-flex items-center gap-gutter-sm rounded-full px-gutter-md py-gutter-xs font-label text-label-md transition-colors duration-state-change ${cls}">
            ${dotHtml}
            <span>${esc(it.label)}</span>
          </button>
        `;
      }).join('');
      filtersEl.querySelectorAll('[data-rpot-squad]').forEach((btn) => {
        btn.addEventListener('click', () => {
          state.rankingPotSquad = btn.getAttribute('data-rpot-squad') || 'all';
          renderRankingPotencialView();
        });
      });
    }

    const q = state.searchQuery.trim().toLowerCase();
    const filtrados = (data.leads || []).filter((ld) => {
      if (state.rankingPotSquad !== 'all' && ld.squad !== state.rankingPotSquad) return false;
      if (!state.rankingPotShowBlocked && ld.bloqueada) return false;
      if (!q) return true;
      const hay = [ld.id, ld.nome_loja, ld.dominio, ld.url_original, ld.url_normalizada, ld.squad, ld.segmento]
        .map((v) => String(v || '').toLowerCase()).join(' ');
      return hay.includes(q);
    });

    if (filtrados.length === 0) {
      podiumEl.innerHTML = `
        <div class="md:col-span-3 rounded-lg bg-surface p-gutter-xl text-center flex flex-col items-center gap-gutter-sm">
          <p class="font-headline text-headline-sm text-ink-primary">Nenhuma loja encontrada neste filtro</p>
          <p class="text-body-sm text-ink-muted">Ajuste a busca, troque o filtro de squad ou ative "Mostrar bloqueadas".</p>
        </div>
      `;
      listWrapEl?.classList.add('hidden');
      listEl.innerHTML = '';
      return;
    }

    const podium = filtrados.slice(0, 3);
    const rest = filtrados.slice(3);

    // Pódio (1º, 2º, 3º) em cards grandes na cor do squad
    podiumEl.innerHTML = podium.map((ld, idx) => {
      const rank = idx + 1;
      const sm = SQUAD_META[ld.squad] || SQUAD_META['Long tail'];
      const rm = riskMeta({ status: 'ok', risco: ld.risco, nivel_risco: ld.nivel_risco });
      const risText = rm.score !== null ? `Risco ${rm.score} · ${rm.shortLabel}` : `Risco · ${rm.shortLabel}`;
      const pot = typeof ld.potencial === 'number' ? ld.potencial : '—';
      const url = safeHttpUrl(ld.url_clicavel || ld.url_normalizada || ld.url_original);
      const dom = displayDomain(ld);
      const key = itemKey(ld);

      return `
        <article class="rounded-lg ${sm.bg} ${sm.text} p-gutter-lg flex flex-col justify-between gap-gutter-lg">
          <header class="flex items-center justify-between gap-gutter-sm">
            <span class="font-headline text-headline-lg text-ink-primary tabular-nums">${rank}º</span>
            <span class="inline-flex items-center gap-gutter-xs rounded-full bg-surface text-ink-primary px-gutter-md py-gutter-xs font-label text-label-sm">
              <span class="font-semibold">${esc(sm.letter)}</span>
              <span>${esc(ld.squad)}</span>
            </span>
          </header>
          <div class="min-w-0">
            <button type="button" data-open-store="${esc(key)}" class="font-headline text-headline-md text-ink-primary mb-gutter-xs hover:underline underline-offset-4 text-left block truncate w-full" title="${esc(ld.nome_loja)}">
              ${esc(ld.nome_loja)}
            </button>
            ${url
              ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer" class="inline-flex items-center text-body-sm text-ink-secondary underline underline-offset-4 hover:text-ink-primary break-all">${esc(dom)} ↗</a>`
              : `<span class="text-body-sm text-ink-secondary break-all">${esc(dom)}</span>`}
            <div class="mt-gutter-md flex items-baseline gap-gutter-xs">
              <span class="font-display text-display-lg text-ink-primary tabular-nums leading-none">${esc(pot)}</span>
              <span class="text-label-sm text-ink-secondary">potencial</span>
            </div>
          </div>
          <footer class="flex items-center justify-between gap-gutter-sm">
            <span class="inline-flex items-center gap-gutter-xs rounded-full bg-surface/80 text-ink-primary px-gutter-sm py-gutter-xs font-label text-label-sm tabular-nums whitespace-nowrap">
              <span class="w-2 h-2 rounded-full ${rm.dot}" aria-hidden="true"></span>
              <span>${esc(risText)}</span>
            </span>
            <button type="button" data-open-store="${esc(key)}" aria-label="Abrir análise completa de ${esc(ld.nome_loja)}" class="w-10 h-10 rounded-full bg-primary text-on-primary inline-flex items-center justify-center shrink-0 hover:bg-ink-secondary transition-colors duration-state-change">
              <span class="material-symbols-outlined text-title-md" aria-hidden="true">arrow_forward</span>
            </button>
          </footer>
        </article>
      `;
    }).join('');

    // Lista do 4º em diante em painel branco
    if (rest.length === 0) {
      listWrapEl?.classList.add('hidden');
      listEl.innerHTML = '';
    } else {
      listWrapEl?.classList.remove('hidden');
      listEl.innerHTML = rest.map((ld, idx) => {
        const rank = idx + 4;
        const rankStr = String(rank).padStart(2, '0');
        const sm = SQUAD_META[ld.squad] || SQUAD_META['Long tail'];
        const rm = riskMeta({ status: 'ok', risco: ld.risco, nivel_risco: ld.nivel_risco });
        const risText = rm.score !== null ? `Risco ${rm.score} · ${rm.shortLabel}` : `Risco · ${rm.shortLabel}`;
        const pot = typeof ld.potencial === 'number' ? ld.potencial : 0;
        const potLabel = typeof ld.potencial === 'number' ? String(ld.potencial) : '—';
        const url = safeHttpUrl(ld.url_clicavel || ld.url_normalizada || ld.url_original);
        const dom = displayDomain(ld);
        const key = itemKey(ld);

        return `
          <li data-blocked="${ld.bloqueada ? 'true' : 'false'}" class="py-gutter-md first:pt-0 last:pb-0 grid grid-cols-1 md:grid-cols-[44px_1fr_110px_190px_160px_40px] items-center gap-gutter-md">
            <span class="font-headline text-headline-sm text-ink-muted tabular-nums">${esc(rankStr)}</span>
            <div class="min-w-0">
              <div class="flex flex-wrap items-baseline gap-gutter-sm">
                <button type="button" data-open-store="${esc(key)}" class="font-title text-title-md text-ink-primary hover:underline underline-offset-4 text-left">
                  ${esc(ld.nome_loja)}
                </button>
                ${url
                  ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer" class="text-body-sm text-ink-secondary underline underline-offset-4 hover:text-ink-primary">${esc(dom)} ↗</a>`
                  : `<span class="text-body-sm text-ink-secondary">${esc(dom)}</span>`}
              </div>
              <p class="text-body-sm text-ink-muted">${esc(confidenceTextPt(ld.confianca))}</p>
            </div>
            <div>
              <span class="inline-flex items-center rounded-full ${sm.bg} ${sm.text} px-gutter-md py-gutter-xs font-label text-label-sm whitespace-nowrap">
                ${esc(ld.squad)}
              </span>
            </div>
            <div class="flex items-center gap-gutter-sm">
              <span class="font-label text-label-lg text-ink-primary tabular-nums w-6">${esc(potLabel)}</span>
              <div class="flex-1 h-1.5 rounded-full bg-surface-muted overflow-hidden">
                <div class="h-full bg-primary rounded-full" style="width: ${Math.max(0, Math.min(100, pot))}%"></div>
              </div>
            </div>
            <span class="inline-flex items-center gap-gutter-xs text-body-sm text-ink-primary tabular-nums whitespace-nowrap">
              <span class="w-2 h-2 rounded-full ${rm.dot}" aria-hidden="true"></span>
              <span>${esc(risText)}</span>
            </span>
            <button type="button" data-open-store="${esc(key)}" aria-label="Abrir análise completa de ${esc(ld.nome_loja)}" class="w-10 h-10 rounded-full bg-primary text-on-primary inline-flex items-center justify-center hover:bg-ink-secondary transition-colors duration-state-change">
              <span class="material-symbols-outlined text-title-md" aria-hidden="true">arrow_forward</span>
            </button>
          </li>
        `;
      }).join('');
    }

    podiumEl.querySelectorAll('[data-open-store]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.selectedKey = btn.getAttribute('data-open-store');
        setView('fila');
      });
    });
    listEl.querySelectorAll('[data-open-store]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.selectedKey = btn.getAttribute('data-open-store');
        setView('fila');
      });
    });
  }

  // -------------------------------------------------------------------------
  // Renderização: VIEW 4B — LEADS X PRODUTOS (Compatibilidade por Produto)
  // -------------------------------------------------------------------------
  async function loadRanking() {
    try {
      const resp = await fetch('/api/ranking');
      if (!resp.ok) return;
      state.ranking = await resp.json();
      const prods = state.ranking.produtos || [];
      if (!state.selectedProductId || !prods.some((p) => p.id === state.selectedProductId)) {
        const defaultProd = prods.find((p) => p.id === 'recuperacao_pix') || prods[0];
        state.selectedProductId = defaultProd ? defaultProd.id : null;
      }
      if (state.view === 'ranking') renderRankingView();
    } catch (_) {}
  }

  function renderRankingView() {
    const data = state.ranking;
    const listBox = document.getElementById('ranking-products-listbox');
    const storeList = document.getElementById('ranking-store-list');
    if (!listBox || !storeList) return;

    if (!data || !data.produtos || data.produtos.length === 0) {
      document.getElementById('ranking-product-title').textContent = 'Sem dados de ranking';
      document.getElementById('ranking-product-desc').textContent = 'Analise um lote de lojas para gerar o ranking de compatibilidade por produto Appmax.';
      document.getElementById('ranking-product-signals').innerHTML = '';
      document.getElementById('ranking-product-count').textContent = '0';
      document.getElementById('ranking-product-limitation').textContent = '';
      storeList.innerHTML = `<li class="py-gutter-lg text-center text-body-sm text-ink-muted">Nenhuma loja elegível analisada ainda.</li>`;
      listBox.innerHTML = '';
      return;
    }

    const q = state.searchQuery.trim().toLowerCase();
    const prods = data.produtos;

    // Se a busca coincidir exatamente com um produto e o produto atual não tiver lojas casando, permitir clicar facilmente
    let selected = prods.find((p) => p.id === state.selectedProductId) || prods[0];
    state.selectedProductId = selected.id;

    // Painel direito: Lista de produtos
    listBox.innerHTML = prods.map((p) => {
      const active = p.id === selected.id;
      const matchesQ = q && (p.nome.toLowerCase().includes(q) || p.nome_curto.toLowerCase().includes(q));
      const rowCls = active
        ? 'bg-lilac-tint'
        : (matchesQ ? 'bg-lilac-tint/45 hover:bg-lilac-tint/70' : 'hover:bg-lilac-tint/60');
      const trackCls = active ? 'bg-surface' : 'bg-surface-muted';
      const labelCls = active ? 'font-semibold text-ink-primary' : 'text-ink-primary';
      const barW = p.total_leads > 0 ? Math.max(6, p.bar_pct) : 0;

      return `
        <li role="option" aria-selected="${active ? 'true' : 'false'}">
          <button type="button" data-select-product="${esc(p.id)}"
            class="product-row w-full rounded-DEFAULT px-gutter-sm py-gutter-xs grid grid-cols-[1fr_56px_28px] items-center gap-gutter-sm text-left transition-colors duration-state-change ${rowCls}">
            <span class="text-body-sm ${labelCls} truncate" title="${esc(p.nome)}">${esc(p.nome_curto)}</span>
            <span class="h-1.5 w-full rounded-full ${trackCls} overflow-hidden">
              <span class="block h-full bg-lilac-accent rounded-full" style="width: ${barW}%"></span>
            </span>
            <span class="text-label-sm ${labelCls} text-right tabular-nums">${p.total_leads}</span>
          </button>
        </li>
      `;
    }).join('');

    listBox.querySelectorAll('[data-select-product]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.selectedProductId = btn.getAttribute('data-select-product');
        renderRankingView();
      });
    });

    const exclEl = document.getElementById('ranking-excluded-note');
    if (exclEl && data.excluidos?.length) {
      exclEl.textContent = data.excluidos.map((e) => e.motivo).join(' ');
    }

    // Card lavanda do produto selecionado
    document.getElementById('ranking-product-title').textContent = selected.nome;
    document.getElementById('ranking-product-desc').textContent = selected.descricao || '';
    document.getElementById('ranking-product-count').textContent = String(selected.total_leads);
    document.getElementById('ranking-product-limitation').textContent =
      `Limitação: ${selected.limitacao || 'Sem confirmação de volume real.'} O fit indica potencial, não resultado garantido.`;

    const sigsEl = document.getElementById('ranking-product-signals');
    sigsEl.innerHTML = (selected.sinais_regra || []).map((s) => `
      <span class="inline-flex items-center rounded-full bg-surface text-ink-primary px-gutter-md py-gutter-xs font-label text-label-sm">
        ${esc(s.rotulo)} · ${s.pontos} ${s.pontos === 1 ? 'pt' : 'pts'}
      </span>
    `).join('');

    // Filtrar lojas pela busca (se não estiver buscando pelo nome do próprio produto)
    const queryMatchesProduct = q && (selected.nome.toLowerCase().includes(q) || selected.nome_curto.toLowerCase().includes(q));
    const leads = (selected.leads || []).filter((ld) => {
      if (!q || queryMatchesProduct) return true;
      const hay = [
        ld.nome_loja,
        ld.dominio,
        ld.url_original,
        ld.squad,
        ...(ld.sinais || []).map((s) => `${s.rotulo} ${s.chip} ${s.trecho}`),
      ].join(' ').toLowerCase();
      return hay.includes(q);
    });

    if (leads.length === 0) {
      storeList.innerHTML = `
        <li class="py-gutter-xl text-center text-body-sm text-ink-muted">
          ${q ? 'Nenhuma loja encontrada para essa busca neste produto.' : 'Nenhuma loja atingiu a pontuação mínima de fit para este produto.'}
        </li>
      `;
      return;
    }

    storeList.innerHTML = leads.map((ld) => {
      const rankNum = String(ld.posicao_produto).padStart(2, '0');
      const rankCls = ld.posicao_produto <= 3 ? 'text-ink-primary' : 'text-ink-muted';
      const sm = getSquadMeta({ status: 'ok', squad: ld.squad });
      const rm = riskMeta({ status: 'ok', risco: ld.risco, nivel_risco: ld.nivel_risco });
      const url = safeHttpUrl(ld.url_normalizada || ld.url_original);
      const dom = displayDomain(ld);
      const key = itemKey(ld);
      const sqLabel = squadBucket({ status: 'ok', squad: ld.squad });
      const chipsHtml = (ld.sinais || []).map((s) => `
        <span class="rounded-full bg-surface-muted text-on-surface-muted px-gutter-sm py-gutter-xs font-label text-label-sm" title="${esc(s.trecho || s.rotulo)}">
          ${esc(s.chip || s.rotulo)}
        </span>
      `).join('');

      return `
        <li class="py-gutter-md first:pt-0 last:pb-0 grid grid-cols-1 sm:grid-cols-[44px_1fr_auto_130px] items-center gap-gutter-md">
          <span class="font-headline text-headline-md ${rankCls} tabular-nums">${esc(rankNum)}</span>

          <div class="flex flex-col gap-gutter-xs min-w-0">
            <div class="flex flex-wrap items-baseline gap-gutter-sm">
              <button type="button" data-open-store="${esc(key)}" class="font-title text-title-md text-ink-primary hover:underline underline-offset-4 text-left">
                ${esc(ld.nome_loja || dom)}
              </button>
              ${url
                ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer" class="text-body-sm text-ink-secondary underline underline-offset-4 hover:text-ink-primary">${esc(dom)} ↗</a>`
                : `<span class="text-body-sm text-ink-secondary">${esc(dom)}</span>`}
            </div>
            <div class="flex flex-wrap items-center gap-gutter-xs">
              ${chipsHtml}
            </div>
          </div>

          <div class="flex flex-col items-start gap-gutter-xs">
            <span class="inline-flex items-center rounded-full ${sm.bg} ${sm.text} px-gutter-md py-gutter-xs font-label text-label-sm whitespace-nowrap">
              ${esc(sqLabel)}
            </span>
            <span class="inline-flex items-center gap-gutter-xs text-body-sm text-ink-secondary whitespace-nowrap">
              <span class="w-2 h-2 rounded-full ${rm.dot}" aria-hidden="true"></span>
              <span>Risco ${esc(rm.shortLabel)}</span>
            </span>
          </div>

          <div class="flex flex-col items-end gap-gutter-xs">
            <span class="font-label text-label-md text-ink-primary tabular-nums">${ld.pontos} de ${ld.max_pontos}</span>
            <div class="w-full h-1 rounded-full bg-surface-muted overflow-hidden">
              <div class="h-full bg-primary rounded-full" style="width: ${Math.min(100, ld.fit_pct)}%"></div>
            </div>
            <span class="text-label-sm text-ink-muted">pontos de fit</span>
          </div>
        </li>
      `;
    }).join('');

    storeList.querySelectorAll('[data-open-store]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.selectedKey = btn.getAttribute('data-open-store');
        setView('fila');
      });
    });
  }

  // -------------------------------------------------------------------------
  // Renderização: VIEW 5 — CRITÉRIOS E PESOS (sem abas, lido de config/*.json)
  // -------------------------------------------------------------------------
  async function loadDocs() {
    const panel = document.getElementById('doc-content-panel');
    try {
      const resp = await fetch('/api/docs');
      state.docs = await resp.json();
      renderDocsPanel();
    } catch (err) {
      if (panel) {
        panel.innerHTML = `<div class="bg-surface rounded-lg p-gutter-xl"><p class="text-risk-blocked text-body-md">Não foi possível carregar os critérios e pesos.</p></div>`;
      }
    }
  }

  function renderWeightsTable(title, rows) {
    const total = rows.reduce((acc, r) => acc + (Number(r.peso) || 0), 0);
    return `
      <section class="bg-surface rounded-lg p-gutter-xl flex flex-col gap-gutter-md">
        <div class="flex items-baseline justify-between gap-gutter-sm">
          <h2 class="font-headline text-headline-md text-ink-primary">${esc(title)}</h2>
          <span class="text-label-sm text-ink-muted tabular-nums">Total ${esc(total)}%</span>
        </div>
        <div class="overflow-x-auto">
          <table class="w-full text-left border-collapse">
            <thead>
              <tr class="border-b border-border-subtle text-ink-muted font-label text-label-sm">
                <th scope="col" class="py-gutter-sm pr-gutter-md font-medium w-[220px]">Critério</th>
                <th scope="col" class="py-gutter-sm px-gutter-md font-medium w-[88px] text-right">Peso</th>
                <th scope="col" class="py-gutter-sm pl-gutter-md font-medium">O que é analisado</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-border-subtle text-body-sm">
              ${rows.map((r) => `
                <tr>
                  <td class="py-gutter-sm pr-gutter-md font-medium text-ink-primary align-top">${esc(r.criterio)}</td>
                  <td class="py-gutter-sm px-gutter-md font-semibold text-ink-primary tabular-nums text-right align-top whitespace-nowrap">${esc(r.peso)}%</td>
                  <td class="py-gutter-sm pl-gutter-md text-ink-secondary align-top">${esc(r.analisado)}</td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      </section>
    `;
  }

  function renderDocsPanel() {
    const panel = document.getElementById('doc-content-panel');
    if (!panel || !state.docs) return;

    const cp = state.docs.criterios_pesos || {};
    const potencial = cp.potencial || [];
    const risco = cp.risco || [];
    const squads = cp.squads || [];
    const portfolio = cp.portfolio || [];

    const squadsHtml = `
      <section class="bg-surface rounded-lg p-gutter-xl flex flex-col gap-gutter-md">
        <div class="flex flex-wrap items-baseline justify-between gap-gutter-sm">
          <h2 class="font-headline text-headline-md text-ink-primary">Squads</h2>
          <span class="text-label-sm text-ink-muted">Avaliados nesta ordem; vale a primeira regra atendida</span>
        </div>
        <ol class="divide-y divide-border-subtle">
          ${squads.map((s) => {
            const sm = SQUAD_META[s.squad] || SQUAD_META['Long tail'];
            return `
              <li class="py-gutter-md first:pt-0 last:pb-0 grid grid-cols-1 sm:grid-cols-[36px_130px_1fr] items-start gap-gutter-md">
                <span class="font-headline text-headline-sm text-ink-muted tabular-nums">${esc(s.ordem)}º</span>
                <div>
                  <span class="inline-flex items-center gap-gutter-xs rounded-full ${sm.bg} ${sm.text} px-gutter-md py-gutter-xs font-label text-label-sm whitespace-nowrap">
                    <span class="font-semibold">${esc(sm.letter)}</span>
                    <span>${esc(s.squad)}</span>
                  </span>
                </div>
                <p class="text-body-sm text-ink-secondary pt-0.5">${esc(s.regra)}</p>
              </li>
            `;
          }).join('')}
        </ol>
      </section>
    `;

    const portfolioHtml = `
      <section class="bg-surface rounded-lg p-gutter-xl flex flex-col gap-gutter-md">
        <div class="flex items-baseline justify-between gap-gutter-sm">
          <h2 class="font-headline text-headline-md text-ink-primary">Portfólio</h2>
          <span class="text-label-sm text-ink-muted tabular-nums">${portfolio.length} produtos</span>
        </div>
        <div class="overflow-x-auto">
          <table class="w-full text-left border-collapse">
            <thead>
              <tr class="border-b border-border-subtle text-ink-muted font-label text-label-sm">
                <th scope="col" class="py-gutter-sm pr-gutter-md font-medium w-[230px]">Produto</th>
                <th scope="col" class="py-gutter-sm px-gutter-md font-medium">Sinais que somam pontos</th>
                <th scope="col" class="py-gutter-sm pl-gutter-md font-medium w-[260px]">Limitação</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-border-subtle text-body-sm">
              ${portfolio.map((p) => {
                const sigChips = (p.sinais || []).map((sg) => `
                  <span class="inline-flex items-center gap-1 rounded-full bg-surface-muted text-on-surface-muted px-gutter-sm py-0.5 font-label text-label-sm">
                    <span>${esc(sg.rotulo)}</span>
                    <span class="text-ink-muted tabular-nums">+${esc(sg.pontos)}</span>
                  </span>
                `).join('');
                return `
                  <tr>
                    <td class="py-gutter-md pr-gutter-md font-medium text-ink-primary align-top">${esc(p.produto)}</td>
                    <td class="py-gutter-md px-gutter-md align-top">
                      <div class="flex flex-wrap gap-gutter-xs">${sigChips}</div>
                    </td>
                    <td class="py-gutter-md pl-gutter-md text-ink-muted align-top">${esc(p.limitacao)}</td>
                  </tr>
                `;
              }).join('')}
            </tbody>
          </table>
        </div>
      </section>
    `;

    panel.innerHTML = `
      <p class="text-body-md text-ink-secondary">
        Cada critério recebe nível de 0 a 5. Dado ausente é tratado como desconhecido, não como zero.
      </p>
      ${renderWeightsTable('Pesos de Potencial', potencial)}
      ${renderWeightsTable('Pesos de Risco', risco)}
      ${squadsHtml}
      ${portfolioHtml}
      <p class="text-label-sm text-ink-subtle pt-gutter-xs">
        Fonte: config/scoring.json, config/squads.json, config/portfolio.json
      </p>
    `;
  }

  // -------------------------------------------------------------------------
  // Renderização: VIEW 6 — CONFIGURAÇÕES
  // -------------------------------------------------------------------------
  function renderConfigView() {
    const c = state.config;
    const badge = document.getElementById('cfg-api-badge');
    if (badge) {
      if (c.modo_sem_ia) {
        badge.innerHTML = `<span class="w-2 h-2 rounded-full bg-risk-low" aria-hidden="true"></span><span class="text-ink-primary">Modo sem API key (determinístico)</span>`;
      } else if (c.api_key_configured) {
        badge.innerHTML = `<span class="w-2 h-2 rounded-full bg-risk-low" aria-hidden="true"></span><span class="text-ink-primary">Chave configurada</span>`;
      } else {
        badge.innerHTML = `<span class="w-2 h-2 rounded-full bg-risk-review" aria-hidden="true"></span><span class="text-ink-secondary">Sem chave no .env — rodando sem IA</span>`;
      }
    }
    const elProv = document.getElementById('cfg-provider');
    if (elProv) elProv.textContent = c.llm_provider || '—';
    const elMod = document.getElementById('cfg-model');
    if (elMod) elMod.textContent = c.llm_model || '—';
    const elEff = document.getElementById('cfg-effort');
    if (elEff) elEff.textContent = c.llm_effort || '—';
    const elPr = document.getElementById('cfg-prompt');
    if (elPr) elPr.textContent = c.prompt_version || '—';

    const iaChk = document.getElementById('cfg-usar-ia');
    if (iaChk) iaChk.checked = state.settings.usar_ia;
    const extChk = document.getElementById('cfg-usar-externas');
    if (extChk) extChk.checked = state.settings.usar_externas;

    const defInfo = document.getElementById('cfg-default-csv-info');
    if (defInfo) {
      defInfo.textContent = state.defaultCsv.exists
        ? `Planilha padrão encontrada: ${state.defaultCsv.path || state.defaultCsv.filename} com ${state.defaultCsv.count} URLs.`
        : 'Nenhuma planilha padrão encontrada em data/. Envie um CSV pela tela de Análise ou Entrada.';
    }
    const defBtn = document.getElementById('cfg-load-default-btn');
    if (defBtn) defBtn.disabled = !state.defaultCsv.exists;
  }

  // -------------------------------------------------------------------------
  // Integração com Backend (API REST + SSE)
  // -------------------------------------------------------------------------
  async function loadInitialState() {
    try {
      const resp = await fetch('/api/state');
      const data = await resp.json();
      state.results = data.results || [];
      state.summary = data.summary || state.summary;
      state.defaultCsv = data.default_csv || state.defaultCsv;
      state.job = data.job || state.job;
      state.config = data.config || state.config;
      if (typeof state.config.usar_ia_default === 'boolean') {
        state.settings.usar_ia = state.config.usar_ia_default;
      }

      if (state.job.active && state.job.job_id) {
        connectJobStream(state.job.job_id);
        setView('analise', { forceCards: true });
      } else if (state.results.length > 0) {
        setView('analise');
      } else {
        setView('entrada');
      }
    } catch (err) {
      showToast('Não foi possível conectar ao servidor backend.', 'error');
    }
  }

  async function uploadCsvFile(file) {
    if (!file) return;
    const fd = new FormData();
    fd.append('file', file);
    try {
      const resp = await fetch('/api/csv/parse', { method: 'POST', body: fd });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'Erro ao ler o CSV.');
      state.pendingCsv = { filename: data.filename, rows: data.rows };
      showToast(`CSV carregado: ${data.filename} (${data.count} URLs).`, 'ok');
      renderEntradaState();
      renderRightPanel();
    } catch (err) {
      showToast(err.message || 'Erro ao ler o CSV.', 'error');
    }
  }

  async function loadDefaultCsv() {
    try {
      const resp = await fetch('/api/csv/parse', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ use_default: true }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'Erro ao carregar data/URLs.csv.');
      state.pendingCsv = { filename: data.filename, rows: data.rows };
      showToast(`Planilha ${data.filename} carregada (${data.count} URLs).`, 'ok');
      renderEntradaState();
      renderRightPanel();
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  function connectJobStream(jobId) {
    if (state.eventSource) {
      state.eventSource.close();
      state.eventSource = null;
    }
    const es = new EventSource(`/api/analyze/stream/${encodeURIComponent(jobId)}`);
    state.eventSource = es;

    es.addEventListener('snapshot', (ev) => {
      const d = JSON.parse(ev.data);
      if (d.results) state.results = d.results;
      if (d.summary) state.summary = d.summary;
      if (d.job) state.job = d.job;
      renderCurrentView();
    });

    es.addEventListener('progress', (ev) => {
      const d = JSON.parse(ev.data);
      if (d.job) state.job = d.job;
      renderLiveBanner();
      renderRightPanel();
      if (state.view === 'analise') renderCardsView();
    });

    es.addEventListener('item', (ev) => {
      const d = JSON.parse(ev.data);
      if (d.item) {
        const k = itemKey(d.item);
        state.recentKeys.add(k);
        state.presentationCache.delete(k);
      }
      if (d.results) state.results = d.results;
      if (d.summary) state.summary = d.summary;
      if (d.job) state.job = d.job;
      renderCurrentView({ preserveDetail: true });
      if (state.view === 'ranking') loadRanking();
    });

    const handleFinish = (ev, tone) => {
      const d = JSON.parse(ev.data);
      if (d.results) state.results = d.results;
      if (d.summary) state.summary = d.summary;
      if (d.job) state.job = d.job;
      es.close();
      state.eventSource = null;
      showToast(state.job.message || 'Análise concluída.', tone);
      renderCurrentView();
      if (state.view === 'ranking') loadRanking();
    };

    es.addEventListener('done', (ev) => handleFinish(ev, 'ok'));
    es.addEventListener('cancelled', (ev) => handleFinish(ev, 'warn'));
    es.addEventListener('error', (ev) => {
      if (ev.data) {
        const d = JSON.parse(ev.data);
        if (d.job) state.job = d.job;
        showToast(d.error || 'Erro durante o processamento.', 'error');
      }
      es.close();
      state.eventSource = null;
      renderCurrentView();
    });
  }

  async function startQueuedBatch(source = 'sidebar') {
    if (state.job.active) {
      await cancelCurrentJob();
      return;
    }
    const limitSel = document.getElementById(source === 'entrada' ? 'entrada-limit-select' : 'sidebar-limit-select');
    const lim = parseInt(limitSel?.value || '0', 10) || 0;

    const items = [];
    let hasCsv = false;
    if (state.pendingCsv && state.pendingCsv.rows.length > 0) {
      hasCsv = true;
      const slice = lim > 0 ? state.pendingCsv.rows.slice(0, lim) : state.pendingCsv.rows;
      items.push(...slice.map((row) => ({ ...row, origem_entrada: 'csv' })));
    }

    const startId = items.length + state.results.length + 1;
    state.pendingUrls.forEach((u, i) => {
      items.push({ id: String(startId + i), url_bruta: u, origem_entrada: 'manual' });
    });

    if (items.length === 0) {
      showToast('Selecione um CSV ou adicione pelo menos uma URL.', 'warn');
      return;
    }

    const mode = hasCsv ? 'replace' : 'append';

    try {
      const resp = await fetch('/api/analyze/batch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          items,
          mode,
          usar_ia: state.settings.usar_ia,
          usar_externas: state.settings.usar_externas,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'Não foi possível iniciar o lote.');

      state.pendingCsv = null;
      state.pendingUrls = [];
      state.filterSquad = 'all';
      state.job = {
        active: true,
        job_id: data.job_id,
        processed: 0,
        total: data.total,
        current_url: items[0].url_bruta,
        status: 'running',
        message: `Iniciando análise de ${data.total} URL(s)…`,
      };
      if (mode === 'replace') {
        state.results = [];
      }
      setView('analise', { forceCards: true });
      connectJobStream(data.job_id);
    } catch (err) {
      showToast(err.message || 'Erro ao iniciar análise.', 'error');
    }
  }

  async function cancelCurrentJob() {
    try {
      await fetch('/api/analyze/cancel', { method: 'POST' });
      showToast('Cancelando após concluir a URL atual…', 'warn');
    } catch (_) {}
  }

  async function analyzeSingleUrlNow(rawUrl, triggerBtn) {
    const trimmed = rawUrl.trim();
    if (!trimmed) return false;
    const prevHtml = triggerBtn ? triggerBtn.innerHTML : '';
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.innerHTML = `<span class="material-symbols-outlined text-title-md pulse-dot" aria-hidden="true">hourglass_top</span>`;
    }
    showToast(`Analisando ${trimmed}…`, 'ok');
    try {
      const resp = await fetch('/api/analyze/single', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          url: trimmed,
          usar_ia: state.settings.usar_ia,
          usar_externas: state.settings.usar_externas,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'Erro ao analisar URL.');
      state.results = data.results;
      state.summary = data.summary;
      state.rankingPotencial = null;
      state.ranking = null;
      if (data.job) state.job = data.job;
      state.selectedKey = itemKey(data.item);
      showToast(`Análise concluída: ${displayStoreName(data.item)}`, 'ok');
      setView('fila');
      return true;
    } catch (err) {
      showToast(err.message || 'Falha ao analisar URL.', 'error');
      return false;
    } finally {
      if (triggerBtn) {
        triggerBtn.disabled = false;
        triggerBtn.innerHTML = prevHtml;
      }
    }
  }

  function triggerDownload(format, useFilters = false) {
    const params = new URLSearchParams();
    if (useFilters) {
      if (state.filterSquad && state.filterSquad !== 'all') params.set('squad', state.filterSquad);
      if (state.searchQuery.trim()) params.set('q', state.searchQuery.trim());
    }
    const qs = params.toString() ? `?${params.toString()}` : '';
    window.location.href = `/api/export/${format}${qs}`;
  }

  // -------------------------------------------------------------------------
  // Drag & drop helper
  // -------------------------------------------------------------------------
  function bindDropzone(el, onFile) {
    if (!el) return;
    const stop = (e) => { e.preventDefault(); e.stopPropagation(); };
    ['dragenter', 'dragover'].forEach((ev) => {
      el.addEventListener(ev, (e) => {
        stop(e);
        el.classList.add('dropzone-active');
      });
    });
    ['dragleave', 'drop'].forEach((ev) => {
      el.addEventListener(ev, (e) => {
        stop(e);
        el.classList.remove('dropzone-active');
      });
    });
    el.addEventListener('drop', (e) => {
      const file = e.dataTransfer?.files?.[0];
      if (file) onFile(file);
    });
  }

  // -------------------------------------------------------------------------
  // Bind de eventos da UI
  // -------------------------------------------------------------------------
  function bindEvents() {
    // Sidebar navigation
    document.querySelectorAll('.nav-btn').forEach((btn) => {
      btn.addEventListener('click', () => setView(btn.getAttribute('data-nav')));
    });

    document.getElementById('brand-home-btn')?.addEventListener('click', () => setView('analise'));

    // Toggle Cards | Tabela
    document.querySelectorAll('[data-switch-view]').forEach((btn) => {
      btn.addEventListener('click', () => setView(btn.getAttribute('data-switch-view')));
    });

    // Global search
    const searchInput = document.getElementById('global-search');
    const clearSearch = document.getElementById('clear-search-btn');
    searchInput?.addEventListener('input', () => {
      state.searchQuery = searchInput.value;
      clearSearch?.classList.toggle('hidden', !state.searchQuery);
      if (state.view === 'entrada' && state.results.length > 0 && state.searchQuery.trim()) {
        setView('analise');
      } else {
        renderCurrentView();
      }
    });
    clearSearch?.addEventListener('click', () => {
      searchInput.value = '';
      state.searchQuery = '';
      clearSearch.classList.add('hidden');
      renderCurrentView();
      searchInput.focus();
    });

    // Top download button
    document.getElementById('top-download-btn')?.addEventListener('click', () => {
      if (state.results.length === 0) {
        showToast('Nenhuma análise salva para exportar ainda.', 'warn');
        return;
      }
      if (state.view === 'ranking-potencial') {
        const params = new URLSearchParams();
        if (state.rankingPotSquad && state.rankingPotSquad !== 'all') params.set('squad', state.rankingPotSquad);
        params.set('mostrar_bloqueadas', state.rankingPotShowBlocked ? 'true' : 'false');
        if (state.searchQuery.trim()) params.set('q', state.searchQuery.trim());
        window.location.href = `/api/ranking-potencial/export?${params.toString()}`;
        return;
      }
      if (state.view === 'ranking' && state.selectedProductId) {
        window.location.href = `/api/ranking/export?produto=${encodeURIComponent(state.selectedProductId)}`;
        return;
      }
      triggerDownload('csv', false);
    });

    // Ranking de potencial: toggle bloqueadas + export CSV
    document.getElementById('toggle-ranking-blocked')?.addEventListener('change', (e) => {
      state.rankingPotShowBlocked = Boolean(e.target.checked);
      renderRankingPotencialView();
    });
    document.getElementById('export-ranking-potencial-btn')?.addEventListener('click', () => {
      const params = new URLSearchParams();
      if (state.rankingPotSquad && state.rankingPotSquad !== 'all') params.set('squad', state.rankingPotSquad);
      params.set('mostrar_bloqueadas', state.rankingPotShowBlocked ? 'true' : 'false');
      if (state.searchQuery.trim()) params.set('q', state.searchQuery.trim());
      window.location.href = `/api/ranking-potencial/export?${params.toString()}`;
    });

    // Ranking CSV exports
    document.getElementById('export-ranking-csv-btn')?.addEventListener('click', () => {
      if (!state.selectedProductId) return;
      const params = new URLSearchParams({ produto: state.selectedProductId });
      if (state.searchQuery.trim()) params.set('q', state.searchQuery.trim());
      window.location.href = `/api/ranking/export?${params.toString()}`;
    });
    document.getElementById('export-ranking-all-csv-btn')?.addEventListener('click', () => {
      window.location.href = '/api/ranking/export';
    });

    // Toast close
    document.getElementById('toast-close')?.addEventListener('click', () => {
      document.getElementById('toast-banner')?.classList.add('hidden');
    });

    // Shared CSV file input
    const fileInput = document.getElementById('global-csv-file');
    fileInput?.addEventListener('change', () => {
      const file = fileInput.files?.[0];
      if (file) uploadCsvFile(file);
      fileInput.value = '';
    });

    // Entrada view actions
    document.getElementById('entrada-choose-csv-btn')?.addEventListener('click', () => fileInput?.click());
    document.getElementById('entrada-use-default-btn')?.addEventListener('click', loadDefaultCsv);
    document.getElementById('entrada-limit-select')?.addEventListener('change', updateEntradaRunButton);
    document.getElementById('entrada-run-csv-btn')?.addEventListener('click', () => startQueuedBatch('entrada'));
    bindDropzone(document.getElementById('entrada-csv-dropzone'), uploadCsvFile);

    document.getElementById('entrada-url-form')?.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const input = document.getElementById('entrada-url-input');
      const errEl = document.getElementById('entrada-url-error');
      const btn = document.getElementById('entrada-add-url-btn');
      const val = input.value.trim();
      if (!val || (!val.includes('.') && !/^https?:\/\//i.test(val))) {
        errEl.classList.remove('hidden');
        input.setAttribute('aria-invalid', 'true');
        return;
      }
      errEl.classList.add('hidden');
      input.removeAttribute('aria-invalid');
      const ok = await analyzeSingleUrlNow(val, btn);
      if (ok) input.value = '';
    });

    // Right sidebar (Nova análise)
    const sideDrop = document.getElementById('sidebar-csv-dropzone');
    sideDrop?.addEventListener('click', () => fileInput?.click());
    sideDrop?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        fileInput?.click();
      }
    });
    bindDropzone(sideDrop, uploadCsvFile);

    document.getElementById('queue-csv-clear')?.addEventListener('click', () => {
      state.pendingCsv = null;
      renderRightPanel();
    });
    document.getElementById('sidebar-limit-select')?.addEventListener('change', renderRightPanel);
    document.getElementById('sidebar-load-default-btn')?.addEventListener('click', loadDefaultCsv);

    document.getElementById('sidebar-url-form')?.addEventListener('submit', (ev) => {
      ev.preventDefault();
      const input = document.getElementById('sidebar-url-input');
      const val = input.value.trim();
      if (!val) return;
      if (!state.pendingUrls.includes(val)) {
        state.pendingUrls.push(val);
      }
      input.value = '';
      renderRightPanel();
    });

    document.getElementById('run-queue-btn')?.addEventListener('click', () => startQueuedBatch('sidebar'));
    document.getElementById('cancel-job-btn')?.addEventListener('click', cancelCurrentJob);
    document.getElementById('live-banner-cancel')?.addEventListener('click', cancelCurrentJob);

    // Resumo clicável (filtrar categorias diretamente na aba Análise)
    document.querySelectorAll('[data-summary-filter]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const group = btn.getAttribute('data-summary-filter') || 'all';
        if (state.filterStatusGroup === group) {
          state.filterStatusGroup = 'all';
        } else {
          state.filterStatusGroup = group;
          state.filterSquad = 'all';
        }
        if (state.view !== 'analise' && state.view !== 'tabela') {
          setView('analise', { forceCards: true });
        } else {
          renderCurrentView();
        }
      });
    });
    document.getElementById('summary-filter-clear')?.addEventListener('click', () => {
      state.filterStatusGroup = 'all';
      renderCurrentView();
    });

    // Table exports
    document.getElementById('export-csv-btn')?.addEventListener('click', () => triggerDownload('csv', true));
    document.getElementById('export-xlsx-btn')?.addEventListener('click', () => triggerDownload('xlsx', true));

    // Método e fontes tabs
    document.querySelectorAll('.doc-tab-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.docTab = btn.getAttribute('data-doc-tab') || 'metodo';
        renderDocsPanel();
      });
    });

    // Configurações
    document.getElementById('cfg-usar-ia')?.addEventListener('change', (e) => {
      state.settings.usar_ia = e.target.checked;
    });
    document.getElementById('cfg-usar-externas')?.addEventListener('change', (e) => {
      state.settings.usar_externas = e.target.checked;
    });
    document.getElementById('cfg-load-default-btn')?.addEventListener('click', async () => {
      await loadDefaultCsv();
      setView(state.results.length > 0 ? 'analise' : 'entrada');
    });
    document.getElementById('cfg-go-entrada-btn')?.addEventListener('click', () => setView('entrada'));
    document.getElementById('cfg-export-csv')?.addEventListener('click', () => triggerDownload('csv', false));
    document.getElementById('cfg-export-xlsx')?.addEventListener('click', () => triggerDownload('xlsx', false));
    document.getElementById('cfg-export-json')?.addEventListener('click', () => triggerDownload('json', false));
    document.getElementById('cfg-clear-btn')?.addEventListener('click', async () => {
      try {
        const resp = await fetch('/api/results/clear', { method: 'POST' });
        const data = await resp.json();
        state.results = data.results || [];
        state.summary = data.summary || state.summary;
        state.job = data.job || state.job;
        state.selectedKey = null;
        state.filterSquad = 'all';
        state.filterStatusGroup = 'all';
        state.rankingPotencial = null;
        state.ranking = null;
        showToast('Análises limpas. Pronto para uma nova entrada.', 'ok');
        setView('entrada');
      } catch (_) {
        showToast('Não foi possível limpar o lote.', 'error');
      }
    });

    // Modal JSON
    const jsonDlg = document.getElementById('json-dialog');
    document.getElementById('close-json-btn')?.addEventListener('click', () => jsonDlg?.close());
    jsonDlg?.addEventListener('click', (e) => {
      if (e.target === jsonDlg) jsonDlg.close();
    });
    document.getElementById('copy-json-btn')?.addEventListener('click', async () => {
      const code = document.getElementById('json-dialog-code')?.textContent || '';
      try {
        await navigator.clipboard.writeText(code);
        showToast('JSON copiado para a área de transferência.', 'ok');
      } catch (_) {
        showToast('Selecione e copie o JSON manualmente.', 'warn');
      }
    });

    setupSortableTable();
  }

  // Inicialização
  bindEvents();
  loadInitialState();
})();

/* NovaShop — Premium Frontend JS */
'use strict';

const API = '';
const TOAST_DURATION = 4000;
let state = {
  products: [], categories: [], filtered: [],
  category: 'All', search: '', sort: 'featured', inStockOnly: false,
  cart: JSON.parse(localStorage.getItem('ns_cart') || '[]'),
  wishlist: JSON.parse(localStorage.getItem('ns_wish') || '[]'),
  promo: null, promoDisc: 0,
  theme: localStorage.getItem('ns_theme') || 'dark',
  cacheTs: 0,
};

/* ======== BOOT ======== */
document.addEventListener('DOMContentLoaded', () => {
  applyTheme(state.theme);
  bindNavbar();
  bindSearch();
  bindFilters();
  bindCart();
  bindWishlist();
  bindModal();
  loadProducts();
  loadInfo();
});

/* ======== THEME ======== */
function applyTheme(t) {
  document.documentElement.setAttribute('data-theme', t);
  document.getElementById('moon-icon').style.display = t === 'dark' ? '' : 'none';
  document.getElementById('sun-icon').style.display  = t === 'light' ? '' : 'none';
  localStorage.setItem('ns_theme', t);
}
function bindNavbar() {
  document.getElementById('theme-btn').onclick = () => {
    state.theme = state.theme === 'dark' ? 'light' : 'dark';
    applyTheme(state.theme);
  };
  document.getElementById('cart-btn').onclick = () => openDrawer('cart');
  document.getElementById('wishlist-btn').onclick = () => openDrawer('wishlist');

  // Hide/show on scroll
  let lastY = 0;
  window.addEventListener('scroll', () => {
    const y = window.scrollY;
    document.getElementById('navbar').classList.toggle('hidden', y > lastY && y > 100);
    lastY = y;
  }, { passive: true });
}

/* ======== SEARCH ======== */
let searchTimer;
function bindSearch() {
  document.getElementById('search-input').addEventListener('input', e => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => { state.search = e.target.value.trim(); filterAndRender(); }, 280);
  });
}

/* ======== FILTERS ======== */
function bindFilters() {
  document.getElementById('sort-select').addEventListener('change', e => { state.sort = e.target.value; filterAndRender(); });
  document.getElementById('in-stock-toggle').addEventListener('change', e => { state.inStockOnly = e.target.checked; filterAndRender(); });
}

function setCategory(cat) {
  state.category = cat;
  document.querySelectorAll('.pill').forEach(p => p.classList.toggle('active', p.dataset.category === cat));
  filterAndRender();
}

function clearFilters() {
  state.search = ''; state.category = 'All'; state.inStockOnly = false; state.sort = 'featured';
  document.getElementById('search-input').value = '';
  document.getElementById('sort-select').value = 'featured';
  document.getElementById('in-stock-toggle').checked = false;
  document.querySelectorAll('.pill').forEach(p => p.classList.toggle('active', p.dataset.category === 'All'));
  filterAndRender();
}
window.clearFilters = clearFilters;

/* ======== DATA ======== */
async function loadProducts() {
  if (state.cacheTs && Date.now() - state.cacheTs < 30000) return filterAndRender();
  renderSkeletons();
  try {
    const r = await fetch(`${API}/api/products?limit=50`);
    if (!r.ok) throw new Error(r.status);
    const data = await r.json();
    state.products = Array.isArray(data) ? data : (data.products || []);
    state.cacheTs = Date.now();
    buildCategoryPills();
    filterAndRender();
  } catch (e) {
    console.error('Products load failed', e);
    document.getElementById('products-grid').innerHTML = '';
    document.getElementById('empty-state').style.display = '';
    toast('Failed to load products', 'error');
  }
}

async function loadInfo() {
  try {
    const r = await fetch(`${API}/api/info`);
    if (!r.ok) return;
    const d = await r.json();
    document.getElementById('footer-version').textContent = d.version || '-';
    document.getElementById('footer-env').textContent = d.environment || '-';
    document.getElementById('footer-pod').textContent = d.pod_hostname || '-';
    document.getElementById('stat-products').textContent = d.product_count || state.products.length;
    document.getElementById('status-dot').style.background = 'var(--green)';
  } catch {}
}

/* ======== CATEGORY PILLS ======== */
function buildCategoryPills() {
  const cats = ['All', ...new Set(state.products.map(p => p.category).filter(Boolean))].sort((a,b) => a === 'All' ? -1 : a.localeCompare(b));
  state.categories = cats;
  const container = document.getElementById('category-pills');
  container.innerHTML = cats.map(c =>
    `<button class="pill${c === state.category ? ' active' : ''}" data-category="${c}" onclick="setCategory('${c}')">${c}</button>`
  ).join('');
}

/* ======== FILTER & SORT ======== */
function filterAndRender() {
  let p = [...state.products];
  if (state.category !== 'All') p = p.filter(x => x.category === state.category);
  if (state.inStockOnly) p = p.filter(x => x.stock > 0);
  if (state.search) {
    const q = state.search.toLowerCase();
    p = p.filter(x => x.name.toLowerCase().includes(q) || (x.description||'').toLowerCase().includes(q));
  }
  switch (state.sort) {
    case 'price_asc':  p.sort((a,b) => a.price_cents - b.price_cents); break;
    case 'price_desc': p.sort((a,b) => b.price_cents - a.price_cents); break;
    case 'rating_desc':p.sort((a,b) => b.rating - a.rating); break;
  }
  state.filtered = p;
  renderProducts(p);
}

/* ======== RENDER ======== */
function renderSkeletons() {
  const grid = document.getElementById('products-grid');
  grid.innerHTML = Array(8).fill(0).map(() => `
    <div class="skel-card">
      <div class="skel-img skeleton"></div>
      <div class="skel-body">
        <div class="skel-line skeleton w30"></div>
        <div class="skel-line skeleton w80"></div>
        <div class="skel-line skeleton w50"></div>
      </div>
    </div>`).join('');
  document.getElementById('empty-state').style.display = 'none';
}

function renderProducts(products) {
  const grid = document.getElementById('products-grid');
  const empty = document.getElementById('empty-state');
  const count = document.getElementById('products-count');

  if (!products.length) { grid.innerHTML = ''; empty.style.display = ''; count.textContent = ''; return; }
  empty.style.display = 'none';
  count.textContent = `${products.length} product${products.length !== 1 ? 's' : ''} found`;

  grid.innerHTML = products.map((p, i) => {
    const disc = p.original_price_cents && p.original_price_cents > p.price_cents
      ? Math.round((1 - p.price_cents / p.price_cents) * 100) : 0;
    const discPct = p.original_price_cents ? Math.round((1 - p.price_cents / p.original_price_cents) * 100) : 0;
    const ss = stockStatus(p);
    const inWish = state.wishlist.some(w => w.id === p.id);
    const imgSrc = p.image_url || '';
    const stars  = renderStars(p.rating || 0);

    return `<article class="product-card" role="listitem" style="animation-delay:${i*0.04}s"
        onclick="openProduct(${p.id})" aria-label="${p.name}">
      <div class="card-badges">
        ${discPct > 0 ? `<span class="badge-pill badge-sale">-${discPct}%</span>` : ''}
        ${ss.code === 'low'  ? `<span class="badge-pill badge-low">Low Stock</span>` : ''}
        ${ss.code === 'out'  ? `<span class="badge-pill badge-out">Out of Stock</span>` : ''}
        ${i < 3 && ss.code !== 'out' ? `<span class="badge-pill badge-new">New</span>` : ''}
      </div>
      <div class="card-img">
        <img src="${imgSrc}" alt="${p.name}" loading="lazy"
          onerror="this.onerror=null;this.src='';this.parentElement.innerHTML='<div style=width:100%;height:100%;display:flex;align-items:center;justify-content:center;color:var(--txt3);font-size:2rem>📦</div>'">
      </div>
      <div class="card-overlay" aria-hidden="true">
        <button class="overlay-btn" onclick="event.stopPropagation();openProduct(${p.id})">Quick View</button>
        <button class="overlay-btn icon-only" onclick="event.stopPropagation();toggleWish(${p.id})" aria-label="Wishlist">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="${inWish ? 'var(--pink)' : 'none'}" stroke="var(--pink)" stroke-width="2">
            <path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/>
          </svg>
        </button>
      </div>
      <div class="card-body">
        <div class="card-category">${p.category || ''}</div>
        <div class="card-name">${p.name}</div>
        <div class="card-rating">
          <div class="stars">${stars}</div>
          <span class="rating-num">${(p.rating||0).toFixed(1)} (${p.review_count||0})</span>
        </div>
        <div class="card-footer">
          <div class="price-block">
            <span class="price-current">${cents(p.price_cents)}</span>
            ${p.original_price_cents && p.original_price_cents > p.price_cents
              ? `<span class="price-original">${cents(p.original_price_cents)}</span>` : ''}
          </div>
          <button class="add-btn" id="add-${p.id}"
            onclick="event.stopPropagation();addToCart(${p.id})"
            ${ss.code === 'out' ? 'disabled style="opacity:0.4;cursor:not-allowed"' : ''}
            aria-label="Add ${p.name} to cart">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M12 5v14M5 12h14"/></svg>
          </button>
        </div>
      </div>
    </article>`;
  }).join('');
}

/* ======== PRODUCT MODAL ======== */
function openProduct(id) {
  const p = state.products.find(x => x.id === id);
  if (!p) return;
  const ss = stockStatus(p);
  const specs = safeParseSpecs(p.specs);
  const inWish = state.wishlist.some(w => w.id === id);
  const discPct = p.original_price_cents && p.original_price_cents > p.price_cents
    ? Math.round((1 - p.price_cents / p.original_price_cents) * 100) : 0;
  const stockPct = p.stock_status === 'Out of Stock' ? 0
    : Math.min(100, Math.round((p.stock / 20) * 100));

  document.getElementById('modal-body').innerHTML = `
    <div class="modal-product">
      <div class="modal-gallery">
        <div class="modal-gallery-main">
          <img id="gallery-main" src="${p.image_url || ''}" alt="${p.name}"
            onerror="this.onerror=null;this.style.display='none'">
        </div>
        <div class="modal-gallery-thumbs">
          <div class="thumb active" onclick="switchThumb(this, '${p.image_url||''}')">
            <img src="${p.image_url || ''}" alt="" onerror="this.style.display='none'">
          </div>
          ${[2,3,4].map(offset => {
            const alt = state.products[(state.products.findIndex(x=>x.id===id) + offset) % state.products.length];
            return `<div class="thumb" onclick="switchThumb(this, '${alt.image_url||''}')">
              <img src="${alt.image_url||''}" alt="" onerror="this.style.display='none'">
            </div>`;
          }).join('')}
        </div>
      </div>

      <div class="modal-info">
        <div class="modal-category">${p.category}</div>
        <h2 class="modal-name" id="modal-product-name">${p.name}</h2>
        <div class="modal-rating">
          <div class="stars">${renderStars(p.rating||0)}</div>
          <span class="rating-num">${(p.rating||0).toFixed(1)} · ${p.review_count||0} reviews</span>
        </div>

        <div class="modal-price">
          <span class="modal-price-cur">${cents(p.price_cents)}</span>
          ${p.original_price_cents && p.original_price_cents > p.price_cents
            ? `<span class="modal-price-orig">${cents(p.original_price_cents)}</span>
               <span class="modal-price-save">Save ${discPct}%</span>` : ''}
        </div>

        <div class="stock-bar">
          <div class="stock-bar-label">
            <span>Availability</span>
            <span>${ss.label}</span>
          </div>
          <div class="stock-track">
            <div class="stock-fill${ss.code === 'low' ? ' low' : ss.code === 'out' ? ' empty' : ''}"
              style="width:${stockPct}%"></div>
          </div>
        </div>

        <p style="font-size:0.875rem;color:var(--txt2);line-height:1.6">${p.description || ''}</p>

        ${Object.keys(specs).length ? `
        <div class="modal-specs">
          <div class="specs-title">Specifications</div>
          <div class="specs-grid">
            ${Object.entries(specs).slice(0,8).map(([k,v]) => `
              <div class="spec-item">
                <div class="spec-key">${k}</div>
                <div class="spec-val">${v}</div>
              </div>`).join('')}
          </div>
        </div>` : ''}

        <div class="qty-stepper">
          <button class="qty-btn" onclick="changeQty(-1)">−</button>
          <span class="qty-val" id="modal-qty">1</span>
          <button class="qty-btn" onclick="changeQty(1)">+</button>
          <span style="font-size:0.78rem;color:var(--txt3);margin-left:4px">${p.stock > 0 ? p.stock + ' left' : 'Out of stock'}</span>
        </div>

        <div class="modal-actions">
          <button class="btn-primary" onclick="addToCartQty(${p.id})"
            ${ss.code === 'out' ? 'disabled style="opacity:0.5;cursor:not-allowed"' : ''}>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="9" cy="21" r="1"/><circle cx="20" cy="21" r="1"/><path d="M1 1h4l2.68 13.39a2 2 0 0 0 2 1.61h9.72a2 2 0 0 0 2-1.61L23 6H6"/></svg>
            Add to Cart
          </button>
          <button class="wish-btn${inWish ? ' active' : ''}" id="modal-wish-btn"
            onclick="toggleWish(${p.id})" aria-label="Add to wishlist">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="${inWish ? 'var(--pink)' : 'none'}" stroke="var(--pink)" stroke-width="2">
              <path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/>
            </svg>
          </button>
        </div>
      </div>
    </div>`;

  window._modalProductId = id;
  window._modalQty = 1;
  window._modalMaxQty = p.stock;

  document.getElementById('product-modal').classList.add('open');
  document.body.style.overflow = 'hidden';
}
window.openProduct = openProduct;

window.switchThumb = function(el, src) {
  document.querySelectorAll('.thumb').forEach(t => t.classList.remove('active'));
  el.classList.add('active');
  const main = document.getElementById('gallery-main');
  if (main) { main.style.opacity = '0'; main.src = src; main.onload = () => { main.style.opacity = '1'; }; }
};

window.changeQty = function(d) {
  window._modalQty = Math.max(1, Math.min(window._modalMaxQty || 10, (window._modalQty || 1) + d));
  const el = document.getElementById('modal-qty');
  if (el) el.textContent = window._modalQty;
};

window.addToCartQty = function(id) {
  const qty = window._modalQty || 1;
  for (let i = 0; i < qty; i++) addToCart(id, true);
  closeModal();
  toast(`Added ${qty} item${qty>1?'s':''} to cart`, 'success');
};

function closeModal() {
  document.getElementById('product-modal').classList.remove('open');
  document.body.style.overflow = '';
}
window.closeModal = closeModal;

function bindModal() {
  document.addEventListener('keydown', e => { if (e.key === 'Escape') { closeModal(); closeReceiptModal(); } });
}

/* ======== CART ======== */
function bindCart() {}

function addToCart(id, silent = false) {
  const p = state.products.find(x => x.id === id);
  if (!p || p.stock === 0) { toast('Item is out of stock', 'warning'); return; }
  const existing = state.cart.find(c => c.id === id);
  if (existing) { existing.qty = Math.min(existing.qty + 1, p.stock); }
  else { state.cart.push({ id, name: p.name, price: p.price_cents, img: p.image_url, qty: 1, stock: p.stock }); }
  saveCart(); updateCartBadge();
  if (!silent) {
    toast(`${p.name} added to cart`, 'success');
    const btn = document.getElementById(`add-${id}`);
    if (btn) { btn.classList.add('added'); setTimeout(() => btn.classList.remove('added'), 1200); }
  }
}
window.addToCart = addToCart;

function saveCart() { localStorage.setItem('ns_cart', JSON.stringify(state.cart)); }

function updateCartBadge() {
  const total = state.cart.reduce((s, c) => s + c.qty, 0);
  const badge = document.getElementById('cart-count');
  badge.textContent = total;
  badge.classList.toggle('show', total > 0);
  if (total > 0) { badge.classList.add('pop'); setTimeout(() => badge.classList.remove('pop'), 300); }
}

function renderCart() {
  const body = document.getElementById('cart-items');
  if (!state.cart.length) { body.innerHTML = '<p style="color:var(--txt3);text-align:center;padding:40px">Your cart is empty</p>'; }
  else {
    body.innerHTML = state.cart.map(item => `
      <div class="cart-item">
        <div class="cart-item-img">
          <img src="${item.img||''}" alt="${item.name}" onerror="this.style.display='none'">
        </div>
        <div class="cart-item-info">
          <div class="cart-item-name">${item.name}</div>
          <div class="cart-item-price">${cents(item.price)} each</div>
          <div class="cart-item-actions">
            <button class="qty-btn" onclick="cartQty(${item.id},-1)">−</button>
            <span class="qty-val">${item.qty}</span>
            <button class="qty-btn" onclick="cartQty(${item.id},1)">+</button>
            <button class="remove-btn" onclick="removeFromCart(${item.id})">Remove</button>
          </div>
        </div>
      </div>`).join('');
  }
  updateCartSummary();
}

window.cartQty = function(id, d) {
  const item = state.cart.find(c => c.id === id);
  if (!item) return;
  item.qty = Math.max(1, Math.min(item.stock, item.qty + d));
  saveCart(); updateCartBadge(); renderCart();
};

window.removeFromCart = function(id) {
  state.cart = state.cart.filter(c => c.id !== id);
  saveCart(); updateCartBadge(); renderCart();
};

function updateCartSummary() {
  const sub = state.cart.reduce((s, c) => s + c.price * c.qty, 0);
  const disc = Math.round(sub * state.promoDisc);
  const tax  = Math.round((sub - disc) * 0.085);
  const total = sub - disc + tax;
  document.getElementById('cart-subtotal').textContent = cents(sub);
  document.getElementById('cart-discount').textContent = `-${cents(disc)}`;
  document.getElementById('discount-row').style.display = disc > 0 ? '' : 'none';
  document.getElementById('cart-tax').textContent = cents(tax);
  document.getElementById('cart-total').textContent = cents(total);
}

window.applyPromo = async function() {
  const code = document.getElementById('promo-input').value.trim().toUpperCase();
  if (!code) return;
  try {
    const r = await fetch(`${API}/api/promo/validate`, { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({code}) });
    const d = await r.json();
    if (d.valid) {
      state.promo = code; state.promoDisc = d.discount_percent / 100;
      document.getElementById('promo-input').className = 'success';
      toast(`Promo ${code} applied — ${d.discount_percent}% off!`, 'success');
    } else {
      state.promo = null; state.promoDisc = 0;
      document.getElementById('promo-input').className = 'error';
      toast('Invalid promo code', 'error');
    }
    updateCartSummary();
  } catch { toast('Could not validate promo', 'error'); }
};

window.checkout = async function() {
  if (!state.cart.length) { toast('Your cart is empty', 'warning'); return; }
  const btn = document.getElementById('checkout-btn');
  btn.disabled = true; btn.innerHTML = '<span class="spinner-sm"></span> Processing...';
  try {
    // Collect guest checkout info
    const customer_name = prompt('Enter your name:', 'Guest User') || 'Guest User';
    const customer_email = prompt('Enter your email:', 'guest@example.com') || 'guest@example.com';
    const shipping_address = prompt('Enter shipping address:', 'Guest Address') || 'Guest Address';
    
    const items = state.cart.map(c => ({ product_id: c.id, quantity: c.qty }));
    const body = { items, customer_name, customer_email, shipping_address };
    if (state.promo) body.promo_code = state.promo;
    const r = await fetch(`${API}/api/orders`, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
    if (!r.ok) { const e = await r.json(); throw new Error(e.detail || 'Order failed'); }
    const order = await r.json();
    closeDrawer('cart');
    showReceipt(order);
    state.cart = []; saveCart(); updateCartBadge();
    state.cacheTs = 0; // invalidate cache so stock updates
    setTimeout(loadProducts, 500);
  } catch (e) { toast(e.message || 'Checkout failed', 'error'); }
  finally { btn.disabled = false; btn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M5 12h14M12 5l7 7-7 7"/></svg> Checkout'; }
};

/* ======== RECEIPT ======== */
function showReceipt(order) {
  const total = order.total_cents || (order.items||[]).reduce((s,i) => s + i.unit_price_cents * i.quantity, 0);
  document.getElementById('receipt-body').innerHTML = `
    <div class="receipt">
      <div class="receipt-check">
        <svg width="36" height="36" viewBox="0 0 24 24" fill="none" stroke="var(--green)" stroke-width="2.5"
          stroke-dasharray="100" stroke-dashoffset="100" style="animation:check-draw 0.5s ease 0.2s forwards">
          <polyline points="20 6 9 17 4 12"/>
        </svg>
      </div>
      <div class="receipt-title">Order Placed! 🎉</div>
      <div style="color:var(--txt3);font-size:0.875rem">Thank you for your purchase</div>
      <div class="receipt-id">#${order.id || order.order_id}</div>
      <table class="receipt-table">
        ${(order.items||[]).map(i => `<tr><td>${i.name||i.product_name||''} × ${i.quantity}</td><td>${cents(i.unit_price_cents * i.quantity)}</td></tr>`).join('')}
        <tr><td colspan="2" style="border:none;padding-top:12px"></td></tr>
        <tr class="receipt-total"><td><strong>Total</strong></td><td><strong>${cents(total)}</strong></td></tr>
      </table>
      <button class="btn-primary full" onclick="closeReceiptModal()">Continue Shopping</button>
    </div>`;
  document.getElementById('receipt-modal').classList.add('open');
}
window.closeReceiptModal = function() { document.getElementById('receipt-modal').classList.remove('open'); };

/* ======== WISHLIST ======== */
function bindWishlist() {}
function updateWishBadge() {
  const badge = document.getElementById('wishlist-count');
  badge.textContent = state.wishlist.length;
  badge.classList.toggle('show', state.wishlist.length > 0);
}
window.toggleWish = function(id) {
  const p = state.products.find(x => x.id === id);
  if (!p) return;
  const idx = state.wishlist.findIndex(w => w.id === id);
  if (idx === -1) { state.wishlist.push({ id, name: p.name, price: p.price_cents, img: p.image_url }); toast(`Added to wishlist ♡`, 'info'); }
  else            { state.wishlist.splice(idx, 1); toast('Removed from wishlist', 'info'); }
  localStorage.setItem('ns_wish', JSON.stringify(state.wishlist));
  updateWishBadge();
  renderWishlist();
};

function renderWishlist() {
  const body = document.getElementById('wishlist-items');
  if (!state.wishlist.length) { body.innerHTML = '<p style="color:var(--txt3);text-align:center;padding:40px">Your wishlist is empty ♡</p>'; return; }
  body.innerHTML = state.wishlist.map(w => `
    <div class="cart-item">
      <div class="cart-item-img"><img src="${w.img||''}" alt="${w.name}" onerror="this.style.display='none'"></div>
      <div class="cart-item-info">
        <div class="cart-item-name">${w.name}</div>
        <div class="cart-item-price">${cents(w.price)}</div>
        <div class="cart-item-actions">
          <button class="btn-secondary sm" onclick="addToCart(${w.id});closeDrawer('wishlist');openDrawer('cart')">Add to Cart</button>
          <button class="remove-btn" onclick="toggleWish(${w.id})">Remove</button>
        </div>
      </div>
    </div>`).join('');
}

/* ======== DRAWER ======== */
function openDrawer(name) {
  if (name === 'cart') { renderCart(); }
  if (name === 'wishlist') { renderWishlist(); }
  document.getElementById(`${name}-drawer`).classList.add('open');
  document.getElementById('overlay').classList.add('active');
  document.body.style.overflow = 'hidden';
}
function closeDrawer(name) {
  document.getElementById(`${name}-drawer`).classList.remove('open');
  document.getElementById('overlay').classList.remove('active');
  document.body.style.overflow = '';
}
window.openDrawer = openDrawer;
window.closeDrawer = closeDrawer;
window.closeAllDrawers = function() { ['cart','wishlist'].forEach(closeDrawer); };

/* ======== TOAST ======== */
function toast(msg, type = 'info', dur = TOAST_DURATION) {
  const icons = {
    success: '<polyline points="20 6 9 17 4 12"/>',
    error:   '<circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/>',
    info:    '<circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/>',
    warning: '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
  };
  const container = document.getElementById('toast-container');
  const toasts = container.querySelectorAll('.toast');
  if (toasts.length >= 3) toasts[0].remove();
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.innerHTML = `
    <svg class="toast-icon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">${icons[type]||icons.info}</svg>
    <span class="toast-msg">${msg}</span>
    <div class="toast-progress" style="animation-duration:${dur}ms"></div>`;
  container.appendChild(el);
  setTimeout(() => { el.classList.add('hiding'); setTimeout(() => el.remove(), 350); }, dur);
}

/* ======== HELPERS ======== */
function cents(c) { return '$' + ((c||0) / 100).toFixed(2); }

function stockStatus(p) {
  if (p.stock_status === 'Out of Stock' || p.stock === 0) return { code:'out', label:'Out of Stock' };
  if (p.stock_status === 'Low Stock'    || p.stock < 5)  return { code:'low', label:`Low Stock — ${p.stock} left` };
  return { code:'in', label:`In Stock (${p.stock})` };
}

function renderStars(rating) {
  return Array.from({ length: 5 }, (_, i) => {
    const filled = rating >= i + 1 ? 'var(--amber)' : rating >= i + 0.5 ? 'url(#half)' : 'var(--bg3)';
    return `<svg class="star" viewBox="0 0 24 24" fill="${filled}" stroke="var(--amber)" stroke-width="1.5">
      <defs><linearGradient id="half" x1="0" x2="1"><stop offset="50%" stop-color="var(--amber)"/><stop offset="50%" stop-color="var(--bg3)"/></linearGradient></defs>
      <polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>
    </svg>`;
  }).join('');
}

function safeParseSpecs(raw) {
  try { return typeof raw === 'string' ? JSON.parse(raw) : (raw || {}); } catch { return {}; }
}

/* Boot badge counts */
updateCartBadge();
updateWishBadge();
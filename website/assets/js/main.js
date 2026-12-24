/* StoryForge 静态介绍页交互：模式标签页、云盘访问码复制、截图大图、入场显示。 */
(function () {
  'use strict';

  var root = document.documentElement;

  function showAllReveals() {
    var nodes = document.querySelectorAll('.reveal');
    for (var i = 0; i < nodes.length; i++) nodes[i].classList.add('is-in');
  }

  try {
    /* ---------- 导演产物的三个模式标签页 ---------- */
    var tabs = Array.prototype.slice.call(document.querySelectorAll('[data-mode-tab]'));
    var panels = Array.prototype.slice.call(document.querySelectorAll('.mode-panel'));

    function activateMode(mode, focusTab) {
      tabs.forEach(function (tab) {
        var active = tab.getAttribute('data-mode-tab') === mode;
        tab.classList.toggle('is-active', active);
        tab.setAttribute('aria-selected', active ? 'true' : 'false');
        tab.setAttribute('tabindex', active ? '0' : '-1');
        if (active && focusTab) tab.focus();
      });
      panels.forEach(function (panel) {
        var active = panel.id === 'mode-' + mode;
        panel.classList.toggle('is-active', active);
        panel.hidden = !active;
      });
    }

    tabs.forEach(function (tab, index) {
      tab.addEventListener('click', function () {
        activateMode(tab.getAttribute('data-mode-tab'), false);
      });
      tab.addEventListener('keydown', function (event) {
        var nextIndex = null;
        if (event.key === 'ArrowRight') nextIndex = (index + 1) % tabs.length;
        else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + tabs.length) % tabs.length;
        else if (event.key === 'Home') nextIndex = 0;
        else if (event.key === 'End') nextIndex = tabs.length - 1;
        if (nextIndex === null) return;
        event.preventDefault();
        activateMode(tabs[nextIndex].getAttribute('data-mode-tab'), true);
      });
    });

    /* ---------- 复制云盘访问码 ---------- */
    var copyButtons = Array.prototype.slice.call(document.querySelectorAll('[data-copy]'));
    copyButtons.forEach(function (btn) {
      var resetTimer = null;
      btn.addEventListener('click', function () {
        var value = btn.getAttribute('data-copy') || '';
        function showResult(text, ok) {
          btn.textContent = text;
          btn.classList.toggle('is-copied', !!ok);
          if (resetTimer) window.clearTimeout(resetTimer);
          resetTimer = window.setTimeout(function () {
            btn.textContent = '复制';
            btn.classList.remove('is-copied');
          }, 1800);
        }
        if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
          navigator.clipboard.writeText(value).then(function () {
            showResult('已复制', true);
          }, function () {
            showResult('请手动复制', false);
          });
        } else {
          showResult('请手动复制', false);
        }
      });
    });

    /* ---------- 截图大图 ---------- */
    var lightbox = document.getElementById('lightbox');
    var lbImg = lightbox ? lightbox.querySelector('.lightbox__img') : null;
    var lbCap = lightbox ? lightbox.querySelector('.lightbox__cap') : null;
    var lbClose = lightbox ? lightbox.querySelector('.lightbox__close') : null;

    function closeLightbox() {
      if (!lightbox) return;
      if (typeof lightbox.close === 'function') lightbox.close();
      else lightbox.removeAttribute('open');
      document.body.style.overflow = '';
    }

    function openLightbox(trigger) {
      if (!lightbox || !lbImg) return;
      var src = trigger.getAttribute('data-lightbox');
      if (!src) return;
      var fullSize = trigger.querySelector('img');
      lbImg.src = src;
      lbImg.alt = fullSize ? fullSize.alt : 'StoryForge 界面截图';
      if (lbCap) lbCap.textContent = trigger.getAttribute('data-caption') || 'StoryForge 界面截图';
      document.body.style.overflow = 'hidden';
      if (typeof lightbox.showModal === 'function') {
        if (!lightbox.open) lightbox.showModal();
      } else {
        lightbox.setAttribute('open', '');
      }
    }

    if (lightbox && lbImg) {
      Array.prototype.forEach.call(document.querySelectorAll('[data-lightbox]'), function (trigger) {
        trigger.addEventListener('click', function () {
          openLightbox(trigger);
        });
      });
      if (lbClose) lbClose.addEventListener('click', closeLightbox);
      lightbox.addEventListener('click', function (event) {
        if (event.target === lightbox) closeLightbox();
      });
      lightbox.addEventListener('close', function () {
        document.body.style.overflow = '';
      });
      lightbox.addEventListener('cancel', function () {
        document.body.style.overflow = '';
      });
    }

    /* ---------- 入场显示：支持时用 IntersectionObserver，不支持则全部显示 ---------- */
    var reveals = Array.prototype.slice.call(document.querySelectorAll('.reveal'));
    if (!('IntersectionObserver' in window) || !reveals.length) {
      showAllReveals();
    } else {
      var observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            entry.target.classList.add('is-in');
            observer.unobserve(entry.target);
          }
        });
      }, { rootMargin: '0px 0px -6% 0px', threshold: 0.05 });

      reveals.forEach(function (el) {
        observer.observe(el);
      });

      // 兜底：页面加载后若仍有视口内元素未触发，直接显示，避免内容被隐藏。
      window.addEventListener('load', function () {
        window.setTimeout(function () {
          reveals.forEach(function (el) {
            var rect = el.getBoundingClientRect();
            if (rect.top < window.innerHeight && rect.bottom > 0) el.classList.add('is-in');
          });
        }, 350);
      });
    }
  } catch (error) {
    showAllReveals();
    if (root) root.classList.remove('js');
    if (window.console && console.error) console.error(error);
  }
})();

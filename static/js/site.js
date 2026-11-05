// 图片记录存在但资源加载失败（网络错误或损坏图片）时显示占位。
document.querySelectorAll("[data-pet-image]").forEach(function (image) {
  function showPlaceholder() {
    image.hidden = true;
    image.nextElementSibling.hidden = false;
  }
  image.addEventListener("error", showPlaceholder);
  if (image.complete && image.naturalWidth === 0) showPlaceholder();
});

document.querySelectorAll("[data-pet-video]").forEach(function (video) {
  function showVideoError() {
    video.hidden = true;
    video.nextElementSibling.hidden = false;
  }
  video.addEventListener("error", showVideoError);
  if (video.error) showVideoError();
});

// 筛选表单：选择后自动提交；空条件不写入地址，保持链接简洁。无脚本时仍可点“应用筛选”。
document.querySelectorAll("form[data-auto-submit]").forEach(function (form) {
  function submitForm() {
    if (form.requestSubmit) form.requestSubmit(); else form.submit();
  }
  form.addEventListener("submit", function () {
    Array.prototype.forEach.call(form.elements, function (field) {
      if (field.name && !field.value) field.disabled = true;
    });
  });
  form.addEventListener("change", function (event) {
    if (event.target.type !== "search") submitForm();
  });
  if (form.id) {
    document.querySelectorAll('select[form="' + form.id + '"]').forEach(function (select) {
      select.addEventListener("change", submitForm);
    });
  }
});
// 从浏览器缓存返回时恢复提交前禁用的空字段。
window.addEventListener("pageshow", function () {
  document.querySelectorAll("form[data-auto-submit] [disabled], [form][disabled]").forEach(function (field) {
    field.disabled = false;
  });
});

// 手机宽度下默认收起筛选面板，已选条件时保持展开。
document.querySelectorAll("[data-filter-panel]").forEach(function (panel) {
  if (window.matchMedia("(max-width: 800px)").matches && !panel.querySelector(".filter-panel__count")) {
    panel.open = false;
  }
});

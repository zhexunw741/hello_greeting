// 后台：危险操作二次确认；批量上下架的全选与按钮状态。
document.addEventListener("click", function (event) {
  var button = event.target.closest("[data-confirm]");
  if (button && !window.confirm(button.getAttribute("data-confirm"))) event.preventDefault();
});

document.querySelectorAll("[data-bulk-form]").forEach(function (form) {
  var boxes = form.querySelectorAll('input[name="pet_ids"]');
  var selectAll = form.querySelector("[data-select-all]");
  var counter = form.querySelector("[data-selected-count]");
  function refresh() {
    var checked = Array.prototype.filter.call(boxes, function (box) { return box.checked; }).length;
    if (counter) counter.textContent = checked;
    form.querySelectorAll("[data-bulk-button]").forEach(function (button) { button.disabled = checked === 0; });
    if (selectAll) {
      selectAll.checked = checked > 0 && checked === boxes.length;
      selectAll.indeterminate = checked > 0 && checked < boxes.length;
    }
  }
  if (selectAll) {
    selectAll.disabled = boxes.length === 0;
    selectAll.addEventListener("change", function () {
      boxes.forEach(function (box) { box.checked = selectAll.checked; });
      refresh();
    });
  }
  boxes.forEach(function (box) { box.addEventListener("change", refresh); });
  refresh();
});

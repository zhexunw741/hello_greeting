$("#feedback-form").on("submit", function (event) {
  event.preventDefault();
  const form = $(this);
  const button = form.find('button[type="submit"]');
  const status = $("#feedback-msg");
  if (button.prop("disabled")) return;
  form.find(".field-error").remove();
  form.find('[aria-invalid="true"]').removeAttr("aria-invalid");
  button.prop("disabled", true);
  form.attr("aria-busy", "true");
  status.removeClass("is-error").text("正在提交，请稍候……");
  $.ajax({
    url: form.attr("action"), type: "POST", data: form.serialize(),
    dataType: "json", timeout: 15000
  }).done(function (res) {
    if (res.code !== 0) {
      status.addClass("is-error").text(res.msg || "提交未成功，请稍后重试");
      return;
    }
    form[0].reset();
    status.text(res.msg || "感谢反馈");
  }).fail(function (xhr) {
    const res = xhr.responseJSON;
    status.addClass("is-error");
    if (xhr.status === 401) {
      status.text("登录已失效，请重新登录后提交");
    } else if (xhr.status === 403) {
      status.text("验证已失效，请刷新页面后提交");
    } else {
      status.text(res && res.msg ? res.msg : "请求失败，请稍后重试");
    }
    if (res && res.errors) {
      Object.entries(res.errors).forEach(function ([name, errors]) {
        const field = form.find(":input").filter(function () { return this.name === name; });
        if (field.length) {
          field.attr("aria-invalid", "true");
          $("<span>").addClass("field-error").text(errors.map(item => item.message).join("；")).insertAfter(field);
        }
      });
      form.find('[aria-invalid="true"]').first().trigger("focus");
    }
  }).always(function () {
    button.prop("disabled", false);
    form.removeAttr("aria-busy");
  });
});

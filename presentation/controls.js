const reveal = document.getElementById("reveal");
const marginal = document.getElementById("marginal");
reveal.addEventListener("click", () => {
  marginal.hidden = !marginal.hidden;
  reveal.setAttribute("aria-expanded", String(!marginal.hidden));
  reveal.textContent = marginal.hidden ? "Reveal marginal return" : "Hide marginal return";
  if (!marginal.hidden && marginal.getBoundingClientRect().bottom > innerHeight)
    marginal.scrollIntoView({block: "nearest"});
});
for (const radio of document.querySelectorAll('input[type="radio"]')) {
  const select = () => {
    if (!radio.checked) return;
    for (const panel of document.querySelectorAll("[data-" + radio.name + "]"))
      panel.hidden = panel.dataset[radio.name] !== radio.value;
  };
  radio.addEventListener("change", select);
  select();
}

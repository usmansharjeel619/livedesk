const picker = document.querySelector('.switch');
picker.hidden = false;
const choices = [...picker.querySelectorAll('button')];
function showRun(selected) {
  choices.forEach((button, index) => {
    button.setAttribute('aria-pressed', index === selected);
    document.getElementById(button.getAttribute('aria-controls')).hidden = index !== selected;
  });
  document.getElementById('count').textContent = '0' + (selected + 1) + ' / 03';
}
choices.forEach((button, index) => button.addEventListener('click', () => showRun(index)));
showRun(0);

document.querySelectorAll('pre').forEach(block => {
  const code = block.querySelector('code');
  const button = document.createElement('button');
  button.textContent = 'Copy commands';
  button.setAttribute('aria-live', 'polite');
  block.append(button);
  button.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(code.textContent);
      button.textContent = 'Copied';
    } catch {
      const selection = window.getSelection();
      selection.selectAllChildren(code);
      button.textContent = 'Selected — copy manually';
    }
    setTimeout(() => button.textContent = 'Copy commands', 2500);
  });
});

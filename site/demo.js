const tabs = [...document.querySelectorAll('[role=tab]')];
const video = document.querySelector('video');
const poster = document.querySelector('#poster');
const play = document.querySelector('#play');

function select(tab) {
  for (const item of tabs) {
    item.setAttribute('aria-selected', item === tab);
    item.tabIndex = item === tab ? 0 : -1;
  }
  const {slug, summary, time, request} = tab.dataset;
  video.pause();
  video.hidden = true;
  poster.hidden = false;
  poster.src = slug + '-focus.webp';
  poster.alt = summary;
  video.src = slug + '.mp4';
  video.setAttribute('aria-label', summary);
  document.querySelector('#panel').setAttribute('aria-labelledby', tab.id);
  document.querySelector('#summary').textContent = summary;
  document.querySelector('#time').textContent = time;
  document.querySelector('#request').textContent = request;
  play.textContent = '▶ Play';
}

tabs.forEach((tab, i) => {
  tab.onclick = () => select(tab);
  tab.onkeydown = event => {
    const next = {ArrowRight: i+1, ArrowLeft: i-1, Home: 0, End: tabs.length-1}[event.key];
    if (next === undefined) return;
    event.preventDefault();
    const target = tabs.at(next % tabs.length);
    target.focus();
    select(target);
  };
});
document.querySelectorAll('[data-target]').forEach(link => {
  link.onclick = () => select(document.getElementById(link.dataset.target));
});

play.onclick = () => {
  poster.hidden = true;
  video.hidden = false;
  if (video.paused) video.play().catch(() => {
    if (video.error) play.textContent = 'Retry';
  });
  else video.pause();
};
video.onplay = () => play.textContent = 'Ⅱ Pause';
video.onpause = () => play.textContent = '▶ Play';
video.onended = () => play.textContent = '↻ Replay';
poster.onclick = () => play.click();

document.querySelectorAll('.copy').forEach(button => {
  button.onclick = async () => {
    const block = button.nextElementSibling;
    try {
      await navigator.clipboard.writeText(block.textContent);
      button.textContent = 'Copied';
    } catch {
      const range = document.createRange();
      range.selectNodeContents(block);
      getSelection().removeAllRanges();
      getSelection().addRange(range);
      button.textContent = 'Selected';
    }
    setTimeout(() => button.textContent = 'Copy', 2000);
  };
});

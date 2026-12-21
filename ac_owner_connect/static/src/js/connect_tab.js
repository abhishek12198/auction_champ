/* Opens the Meet tab before the rest of the panel script runs. */
window.acConnectOpenFloor = window.acConnectOpenFloor || function (btn) {
    var panes = document.querySelectorAll('.oc-tab-pane');
    var tabs = document.querySelectorAll('.oc-tab-btn');
    var floor = document.getElementById('ocTabFloor');
    var i;
    for (i = 0; i < panes.length; i++) panes[i].classList.remove('oc-tab-active');
    for (i = 0; i < tabs.length; i++) tabs[i].classList.remove('oc-tab-btn-active');
    if (floor) floor.classList.add('oc-tab-active');
    if (btn) btn.classList.add('oc-tab-btn-active');
};

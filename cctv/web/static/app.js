(function(){
  var csrf = document.querySelector('meta[name=csrf]');
  csrf = csrf ? csrf.content : '';
  function post(url, body){
    return fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
      body:JSON.stringify(body)}).then(function(r){return r.json().then(function(j){j._ok=r.ok;return j;});});
  }
  var box = document.getElementById('ptz');
  if(box){
    var id = box.dataset.cam, msg = document.getElementById('ptzmsg');
    function show(j){ msg.textContent = j.error ? j.error : (j.state && j.state.pan!==undefined ?
      'pan '+j.state.pan+'  tilt '+j.state.tilt+'  zoom '+j.state.zoom : ''); }
    box.querySelectorAll('button[data-move]').forEach(function(b){
      var v = b.dataset.move.split(',').map(Number);
      function go(e){ e.preventDefault(); post('/api/cameras/'+id+'/ptz',{action:'move',pan:v[0],tilt:v[1],zoom:v[2]}).then(show); }
      function stop(){ post('/api/cameras/'+id+'/ptz',{action:'stop'}).then(show); }
      b.addEventListener('pointerdown',go); b.addEventListener('pointerup',stop);
      b.addEventListener('pointerleave',function(e){ if(e.buttons) stop(); });
    });
    var pre = document.getElementById('preset');
    document.getElementById('goto').onclick = function(){ post('/api/cameras/'+id+'/ptz',{action:'goto',preset:+pre.value}).then(show); };
    document.getElementById('setp').onclick = function(){ post('/api/cameras/'+id+'/ptz',{action:'set',preset:+pre.value}).then(show); };
  }
  // dashboard: refresh online status dots every 5s
  if(document.getElementById('grid')){
    setInterval(function(){
      fetch('/api/cameras').then(function(r){return r.json();}).then(function(list){
        list.forEach(function(c){
          var d = document.querySelector('[data-dot="'+c.id+'"]'); if(!d) return;
          d.className = 'dot' + (c.status.online ? (c.status.motion ? ' mo' : ' on') : '');
        });
      }).catch(function(){});
    }, 5000);
  }
})();

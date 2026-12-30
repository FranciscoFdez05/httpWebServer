// Todo el JavaScript de la aplicación vive aquí, y ninguna plantilla lleva un
// <script> en línea ni un onclick. No es una cuestión de orden: es lo que
// permite servir una Content-Security-Policy con "script-src 'self'" sin
// 'unsafe-inline'. Con 'unsafe-inline' la CSP no frena un XSS —que es lo único
// para lo que sirve—, porque el script inyectado se ejecutaría igual.
//
// El precio es que los datos que antes iban como argumentos de la llamada
// (openPreview(3, 'image/png', ...)) ahora viajan en atributos data-* y se leen
// desde aquí.
(function () {
  'use strict';

  // ── Modales ────────────────────────────────────────────────────────────────
  function closeModal(id) {
    const overlay = document.getElementById(id);
    if (!overlay) return;
    overlay.classList.remove('open');
    // Aviso para quien tenga trabajo en marcha dentro del modal (la prueba de
    // velocidad lo usa para cortarse).
    overlay.dispatchEvent(new Event('modal-cerrado'));
    // El cuerpo de la vista previa se vacía al cerrar: si no, el <video> o el
    // <audio> siguen sonando detrás del modal cerrado.
    const previewBody = document.getElementById('preview-body');
    if (id === 'preview-overlay' && previewBody) {
      previewBody.innerHTML = '';
    }
  }

  function openModal(id) {
    const overlay = document.getElementById(id);
    if (overlay) overlay.classList.add('open');
  }

  // Abre un modal con formulario y deja el cursor en su campo de texto.
  function abrirModalConCampo(id) {
    openModal(id);
    const campo = document.querySelector('#' + id + ' input[type="text"]');
    if (campo) {
      campo.focus();
      campo.select();
    }
  }

  // ── Vista previa ───────────────────────────────────────────────────────────
  function openPreview(fileId, mimeType, name) {
    const body = document.getElementById('preview-body');
    if (!body) return;
    const url = '/preview/' + encodeURIComponent(fileId);
    body.innerHTML = '';

    let element;
    if (mimeType.indexOf('image/') === 0) {
      element = document.createElement('img');
      element.src = url;
      element.alt = name;
    } else if (mimeType === 'application/pdf') {
      element = document.createElement('embed');
      element.src = url;
      element.type = 'application/pdf';
    } else if (mimeType.indexOf('audio/') === 0 || mimeType.indexOf('video/') === 0) {
      element = document.createElement(mimeType.indexOf('audio/') === 0 ? 'audio' : 'video');
      element.src = url;
      element.controls = true;
      element.className = 'preview-media';
    } else {
      element = document.createElement('iframe');
      element.src = url;
    }
    body.appendChild(element);

    const title = document.getElementById('preview-title');
    if (title) title.textContent = 'Vista previa — ' + name;
    openModal('preview-overlay');
  }

  function openProps(data) {
    const campos = {
      'prop-name': data.name,
      'prop-uploader': data.uploader,
      'prop-visibility': data.visibility === 'public' ? 'Público' : 'Privado',
      'prop-size': data.size,
      'prop-mime': data.mime,
      'prop-date': data.date,
      'prop-modified': data.modified || 'Nunca'
    };
    Object.keys(campos).forEach(function (id) {
      const celda = document.getElementById(id);
      // textContent y no innerHTML: el nombre del fichero lo elige quien sube,
      // así que es texto ajeno y no puede acabar interpretándose como HTML.
      if (celda) celda.textContent = campos[id] || '';
    });
    const cuerpo = document.getElementById('props-exif-body');
    const estado = document.getElementById('props-exif-estado');
    cuerpo.innerHTML = '';
    if (data.exif) {
      cargarExif(data.fileId, cuerpo, estado);
    } else {
      // Sin exiftool no hay nada que pedir, pero se dice por qué: si no, la
      // sección vacía parece un fallo.
      estado.textContent = 'exiftool no está instalado en el servidor.';
    }
    openModal('props-overlay');
  }

  // ── Metadatos (exiftool) ───────────────────────────────────────────────────
  // Contador de peticiones: si se abre otro fichero antes de que responda el
  // primero, la respuesta tardía no debe pintar encima de la nueva. Es único
  // para los dos modales porque solo uno puede estar abierto a la vez.
  let exifPeticion = 0;

  function pintarExif(etiquetas, cuerpo) {
    cuerpo.innerHTML = '';
    let grupoActual = null;
    etiquetas.forEach(function (e) {
      if (e.grupo !== grupoActual) {
        grupoActual = e.grupo;
        const filaGrupo = document.createElement('tr');
        filaGrupo.className = 'exif-grupo';
        const celdaGrupo = document.createElement('td');
        celdaGrupo.colSpan = 2;
        celdaGrupo.textContent = e.grupo;
        filaGrupo.appendChild(celdaGrupo);
        cuerpo.appendChild(filaGrupo);
      }
      const fila = document.createElement('tr');
      fila.dataset.grupo = e.grupo;
      const nombre = document.createElement('td');
      const valor = document.createElement('td');
      // textContent: los valores salen del propio fichero subido (título,
      // autor, comentarios) y son texto ajeno, nunca HTML.
      nombre.textContent = e.nombre;
      valor.textContent = e.valor;
      fila.appendChild(nombre);
      fila.appendChild(valor);
      cuerpo.appendChild(fila);
    });
  }

  function filtrarExif() {
    const texto = document.getElementById('exif-filtro').value.trim().toLowerCase();
    const visiblesPorGrupo = {};
    document.querySelectorAll('#exif-body tr[data-grupo]').forEach(function (fila) {
      const coincide = !texto || fila.textContent.toLowerCase().indexOf(texto) !== -1 ||
        fila.dataset.grupo.toLowerCase().indexOf(texto) !== -1;
      fila.classList.toggle('hidden', !coincide);
      if (coincide) visiblesPorGrupo[fila.dataset.grupo] = true;
    });
    document.querySelectorAll('#exif-body tr.exif-grupo').forEach(function (fila) {
      fila.classList.toggle('hidden', !visiblesPorGrupo[fila.textContent]);
    });
  }

  function openExif(fileId, name) {
    const estadoTexto = document.getElementById('exif-estado');
    const filtro = document.getElementById('exif-filtro');
    document.getElementById('exif-title').textContent = 'Metadatos — ' + name;
    document.getElementById('exif-body').innerHTML = '';
    filtro.value = '';
    filtro.classList.add('hidden');
    openModal('exif-overlay');
    cargarExif(fileId, document.getElementById('exif-body'), estadoTexto, function () {
      filtro.classList.remove('hidden');
    });
  }

  function cargarExif(fileId, cuerpo, estadoTexto, alPintar) {
    estadoTexto.textContent = 'Leyendo metadatos…';
    const peticion = ++exifPeticion;
    fetch('/metadata/' + encodeURIComponent(fileId), {cache: 'no-store'})
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (datos) {
          if (!r.ok) throw new Error(datos.error || 'No se pudieron leer los metadatos.');
          return datos;
        });
      })
      .then(function (datos) {
        if (peticion !== exifPeticion) return;
        if (!datos.etiquetas || !datos.etiquetas.length) {
          estadoTexto.textContent = 'Este archivo no tiene metadatos.';
          return;
        }
        estadoTexto.textContent = datos.etiquetas.length + ' etiquetas' +
          (datos.recortado ? ' (lista recortada: hay más)' : '');
        if (alPintar) alPintar();
        pintarExif(datos.etiquetas, cuerpo);
      })
      .catch(function (err) {
        if (peticion !== exifPeticion) return;
        estadoTexto.textContent = err.message;
      });
  }

  // ── Comando wget ───────────────────────────────────────────────────────────
  function openWget(data) {
    const campo = document.getElementById('wget-command');
    campo.value = data.command;
    document.getElementById('wget-private').classList.toggle('hidden', !!data.public);
    document.getElementById('wget-copy').textContent = 'Copiar';
    openModal('wget-overlay');
    campo.focus();
    campo.select();
  }

  function copyWget() {
    const campo = document.getElementById('wget-command');
    const boton = document.getElementById('wget-copy');
    const hecho = function () { boton.textContent = 'Copiado'; };
    campo.select();
    // navigator.clipboard solo existe en contexto seguro, y la app se sirve
    // por http en la LAN: de ahí el respaldo con execCommand.
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(campo.value).then(hecho);
    } else if (document.execCommand('copy')) {
      hecho();
    }
  }

  // ── Enlace QR de descarga ──────────────────────────────────────────────────
  function copiarEnlace(boton) {
    const campo = document.getElementById(boton.dataset.campo);
    if (!campo) return;
    const hecho = function () { boton.textContent = 'Copiado'; };
    campo.select();
    // Mismo respaldo que copyWget: por http en la LAN no hay navigator.clipboard.
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(campo.value).then(hecho);
    } else if (document.execCommand('copy')) {
      hecho();
    }
  }

  // Todos los QR (uno por dirección del servidor) llegan ya pintados: el
  // token no se guarda, así que no se puede pedir otro QR al servidor después.
  function mostrarOrigenEnlace(selector) {
    document.querySelectorAll('[data-enlace-opcion]').forEach(function (bloque) {
      bloque.classList.toggle('hidden', bloque.dataset.enlaceOpcion !== selector.value);
    });
  }

  // ── Buscador y filtros de la lista de archivos ─────────────────────────────
  // Todo ocurre sobre las filas ya pintadas: el servidor solo manda lo que el
  // usuario puede ver, así que filtrar aquí no puede enseñar nada de más.
  const TIPOS_DOCUMENTO = [
    'application/pdf', 'application/msword', 'application/rtf',
    'application/vnd.ms-excel', 'application/vnd.ms-powerpoint',
    'application/json', 'application/xml'
  ];
  const TIPOS_COMPRIMIDO = [
    'application/zip', 'application/x-tar', 'application/gzip',
    'application/x-gzip', 'application/x-7z-compressed',
    'application/x-rar-compressed', 'application/vnd.rar', 'application/x-bzip2',
    'application/x-xz'
  ];

  function categoriaMime(mime) {
    const tipo = (mime || '').toLowerCase();
    if (tipo.indexOf('image/') === 0) return 'imagen';
    if (tipo.indexOf('video/') === 0) return 'video';
    if (tipo.indexOf('audio/') === 0) return 'audio';
    if (TIPOS_COMPRIMIDO.indexOf(tipo) !== -1) return 'comprimido';
    // Los formatos de Office y LibreOffice tienen decenas de subtipos: se
    // reconocen por el prefijo en vez de listarlos todos.
    if (tipo.indexOf('text/') === 0 || TIPOS_DOCUMENTO.indexOf(tipo) !== -1 ||
        tipo.indexOf('application/vnd.openxmlformats-officedocument') === 0 ||
        tipo.indexOf('application/vnd.oasis.opendocument') === 0) return 'documento';
    return 'otro';
  }

  // Sin mayúsculas ni tildes: buscar "cancion" tiene que encontrar "Canción".
  function normalizar(texto) {
    return (texto || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  }

  const COMPARADORES = {
    'fecha-desc': function (a, b) { return a.fecha < b.fecha ? 1 : a.fecha > b.fecha ? -1 : 0; },
    'fecha-asc': function (a, b) { return a.fecha < b.fecha ? -1 : a.fecha > b.fecha ? 1 : 0; },
    'nombre-asc': function (a, b) { return a.nombreOrden.localeCompare(b.nombreOrden, 'es', {numeric: true}); },
    'nombre-desc': function (a, b) { return b.nombreOrden.localeCompare(a.nombreOrden, 'es', {numeric: true}); },
    'tamano-desc': function (a, b) { return b.tamano - a.tamano; },
    'tamano-asc': function (a, b) { return a.tamano - b.tamano; }
  };

  function iniciarFiltros(caja) {
    const cuerpo = document.getElementById('file-rows');
    if (!cuerpo) return;
    const campoNombre = document.getElementById('filtro-nombre');
    const campoTipo = document.getElementById('filtro-tipo');
    const campoVisibilidad = document.getElementById('filtro-visibilidad');
    const campoUploader = document.getElementById('filtro-uploader');
    const campoOrden = document.getElementById('filtro-orden');
    const cuenta = document.getElementById('filtro-cuenta');
    const vacio = document.getElementById('filtro-vacio');
    const todoEnCarpetas = document.getElementById('filtro-todo-en-carpetas');
    const tabla = cuerpo.closest('.table-wrap');

    // Lo que se compara se calcula una vez al cargar, no en cada tecla.
    const filas = Array.from(cuerpo.rows).map(function (fila, indice) {
      const d = fila.dataset;
      return {
        fila: fila,
        indice: indice,
        nombre: normalizar(d.nombre),
        nombreOrden: d.nombre || '',
        tipo: categoriaMime(d.mime),
        visibilidad: d.visibility,
        uploader: d.uploader,
        tamano: Number(d.size) || 0,
        fecha: d.fecha || '',
        enCarpeta: 'enCarpeta' in d  // solo se marca en la portada
      };
    });

    const aplicar = function () {
      const terminos = normalizar(campoNombre.value).split(/\s+/).filter(Boolean);
      const tipo = campoTipo.value;
      const visibilidad = campoVisibilidad.value;
      const uploader = campoUploader.value;
      const comparar = COMPARADORES[campoOrden.value] || COMPARADORES['fecha-desc'];

      const filtrando = Boolean(terminos.length || tipo || visibilidad || uploader);

      let visibles = 0;
      filas.forEach(function (f) {
        // Cada palabra por separado: "factura 2025" encuentra
        // "2025-factura-enero.pdf".
        // En la portada, lo que está en una carpeta solo sale al buscar.
        const coincide =
          (filtrando || !f.enCarpeta) &&
          terminos.every(function (t) { return f.nombre.indexOf(t) !== -1; }) &&
          (!tipo || f.tipo === tipo) &&
          (!visibilidad || f.visibilidad === visibilidad) &&
          (!uploader || f.uploader === uploader);
        f.fila.classList.toggle('hidden', !coincide);
        if (coincide) visibles++;
      });

      // El índice original desempata: Array.sort no es estable en todos los
      // navegadores antiguos y las filas empatadas bailarían al teclear.
      const ordenadas = filas.slice().sort(function (a, b) {
        return comparar(a, b) || a.indice - b.indice;
      });
      const fragmento = document.createDocumentFragment();
      ordenadas.forEach(function (f) { fragmento.appendChild(f.fila); });
      cuerpo.appendChild(fragmento);

      cuenta.textContent = filtrando ? visibles + ' de ' + filas.length : '';
      if (tabla) tabla.classList.toggle('hidden', visibles === 0);
      if (vacio) vacio.classList.toggle('hidden', visibles !== 0 || !filtrando);
      // Hay filas pero ninguna se ve sin filtrar: están todas en carpetas.
      if (todoEnCarpetas) todoEnCarpetas.classList.toggle('hidden', visibles !== 0 || filtrando);
    };

    caja.addEventListener('input', aplicar);
    caja.addEventListener('change', aplicar);
    document.getElementById('filtro-limpiar').addEventListener('click', function () {
      campoNombre.value = '';
      campoTipo.value = campoVisibilidad.value = campoUploader.value = '';
      campoOrden.value = 'fecha-desc';
      aplicar();
      campoNombre.focus();
    });
    // Escape dentro del buscador lo vacía (el resto de Escape cierra modales,
    // que aquí no hay abiertos mientras se escribe).
    campoNombre.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && campoNombre.value) {
        campoNombre.value = '';
        aplicar();
      }
    });
    // El navegador puede restaurar los valores al volver con "atrás".
    aplicar();
  }

  // ── Acciones en lote ───────────────────────────────────────────────────────
  // Las casillas viven en las filas y pertenecen al formulario por el atributo
  // form, así que el envío no necesita JavaScript; esto solo pinta la barra,
  // la cuenta y la confirmación.
  function iniciarLote(form) {
    const casillas = Array.from(document.querySelectorAll('input.sel-fichero'));
    const todos = document.getElementById('sel-todos');
    const cuenta = document.getElementById('lote-cuenta');
    const accion = document.getElementById('lote-accion');
    const carpeta = document.getElementById('lote-carpeta');

    const marcadas = function () {
      return casillas.filter(function (c) { return c.checked; });
    };
    // "Seleccionar todos" se refiere a lo que se ve: con un filtro puesto,
    // marcar archivos ocultos sorprendería al aplicar la acción.
    const visibles = function () {
      return casillas.filter(function (c) { return !c.closest('tr').classList.contains('hidden'); });
    };

    const pintar = function () {
      const n = marcadas().length;
      form.classList.toggle('hidden', n === 0);
      if (accion) carpeta.classList.toggle('hidden', accion.value !== 'move');
      cuenta.textContent = n + (n === 1 ? ' seleccionado' : ' seleccionados');
      if (todos) {
        const vis = visibles();
        const marcadasVisibles = vis.filter(function (c) { return c.checked; }).length;
        todos.checked = vis.length > 0 && marcadasVisibles === vis.length;
        todos.indeterminate = marcadasVisibles > 0 && marcadasVisibles < vis.length;
      }
    };

    casillas.forEach(function (c) { c.addEventListener('change', pintar); });
    // Quien no puede gestionar ninguno solo tiene el botón del ZIP.
    if (accion) accion.addEventListener('change', pintar);
    if (todos) {
      todos.addEventListener('change', function () {
        visibles().forEach(function (c) { c.checked = todos.checked; });
        pintar();
      });
    }
    document.getElementById('lote-limpiar').addEventListener('click', function () {
      casillas.forEach(function (c) { c.checked = false; });
      pintar();
    });
    // Al filtrar cambia qué filas se ven, y con ello el estado de "todos".
    const filtros = document.getElementById('file-filters');
    if (filtros) {
      filtros.addEventListener('input', pintar);
      filtros.addEventListener('change', pintar);
    }

    form.addEventListener('submit', function (e) {
      if (!accion || (e.submitter && e.submitter.hasAttribute('data-sin-confirmar'))) return;
      const n = marcadas().length;
      // Mover se deshace moviendo otra vez: no hace falta confirmarlo.
      if (n && accion.value === 'move') return;
      const textos = {
        'delete': form.dataset.papelera
          ? '¿Mover ' + n + ' archivo(s) a la papelera? Se podrán recuperar durante ' + form.dataset.papelera + ' días.'
          : '¿Eliminar ' + n + ' archivo(s)? No se puede deshacer.',
        'public': '¿Hacer públicos ' + n + ' archivo(s)? Cualquiera podrá descargarlos sin iniciar sesión.',
        'private': '¿Hacer privados ' + n + ' archivo(s)? Se revocarán los enlaces QR de los que eran públicos.'
      };
      if (!n || !window.confirm(textos[accion.value] || '¿Aplicar a ' + n + ' archivo(s)?')) {
        e.preventDefault();
      }
    });
    // El navegador puede restaurar las casillas marcadas al volver con "atrás".
    pintar();
  }

  // ── Lista de destinatarios (subida y permisos) ─────────────────────────────
  // Solo se muestra al elegir "privado — seleccionar personas".
  function sincronizarListaUsuarios() {
    const lista = document.getElementById('user-list');
    if (!lista) return;
    const elegido = document.querySelector('input[name="visibility"]:checked');
    lista.classList.toggle('hidden', !elegido || elegido.value !== 'private_select');
  }

  // ── Subida con barra de progreso ───────────────────────────────────────────
  function formatBytes(bytes) {
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let size = bytes, i = 0;
    while (size >= 1024 && i < units.length - 1) { size /= 1024; i++; }
    return size.toFixed(i === 0 ? 0 : 1) + ' ' + units[i];
  }

  function formatTime(seconds) {
    if (!isFinite(seconds) || seconds < 0) return '--';
    seconds = Math.round(seconds);
    const m = Math.floor(seconds / 60);
    const s = seconds % 60;
    return m > 0 ? m + ' min ' + s + ' s' : s + ' s';
  }

  // El navegador sustituye la selección de un <input type="file"> cada vez que
  // se abre el diálogo, así que elegir archivos de dos carpetas en dos tandas
  // dejaba solo la segunda. Se guarda la lista acumulada aparte y se vuelve a
  // escribir en input.files con un DataTransfer: así el "required" del campo y
  // el FormData(form) de la subida siguen viendo todos los archivos sin más
  // cambios. Sin DataTransfer (navegadores muy viejos) queda el comportamiento
  // original de reemplazar.
  function prepararSelectorArchivos(input) {
    const list = document.getElementById('file-list');
    let elegidos = [];
    let acumula = true;
    try { new DataTransfer(); } catch (err) { acumula = false; }

    const clave = function (f) { return f.name + '|' + f.size + '|' + f.lastModified; };

    const volcar = function () {
      const dt = new DataTransfer();
      elegidos.forEach(function (f) { dt.items.add(f); });
      input.files = dt.files;
    };

    const pintar = function () {
      list.innerHTML = '';
      elegidos.forEach(function (file, i) {
        const li = document.createElement('li');
        const nombre = document.createElement('span');
        nombre.textContent = file.name + ' (' + formatBytes(file.size) + ')';
        li.appendChild(nombre);
        if (acumula) {
          const quitar = document.createElement('button');
          quitar.type = 'button';
          quitar.className = 'file-list-quitar';
          quitar.textContent = 'Quitar';
          quitar.setAttribute('aria-label', 'Quitar ' + file.name);
          quitar.addEventListener('click', function () {
            elegidos.splice(i, 1);
            volcar();
            pintar();
          });
          li.appendChild(quitar);
        }
        list.appendChild(li);
      });
    };

    input.addEventListener('change', function () {
      const nuevos = Array.from(input.files);
      if (!acumula) {
        elegidos = nuevos;
        pintar();
        return;
      }
      // Cancelar el diálogo dispara "change" con la lista vacía en algunos
      // navegadores: no debe borrar lo ya elegido.
      const vistos = new Set(elegidos.map(clave));
      nuevos.forEach(function (f) {
        if (!vistos.has(clave(f))) {
          vistos.add(clave(f));
          elegidos.push(f);
        }
      });
      volcar();
      pintar();
    });
  }

  // Barra de progreso compartida por las dos formas de subir. Enseña la
  // velocidad de los últimos segundos, no la media desde el principio: al
  // empezar, el navegador vuelca de golpe unos megas en el búfer del socket y
  // los da por "enviados", así que la media arranca disparada y luego baja
  // durante toda la subida, como si el servidor fuera frenando.
  function crearProgreso() {
    const VENTANA_MS = 5000;
    const caja = document.getElementById('upload-progress');
    const fill = document.getElementById('upload-progress-fill');
    const pctLabel = document.getElementById('upload-progress-pct');
    const speedLabel = document.getElementById('upload-progress-speed');
    const etaLabel = document.getElementById('upload-progress-eta');
    let muestras = [];
    caja.classList.remove('hidden');
    return {
      // Tras un corte o al reanudar: lo que ya estaba no cuenta como velocidad.
      reiniciar: function () { muestras = []; },
      mensaje: function (texto) {
        speedLabel.textContent = '';
        etaLabel.textContent = texto;
      },
      pintar: function (enviado, total) {
        const ahora = Date.now();
        muestras.push({ t: ahora, enviado: enviado });
        while (muestras.length > 2 && ahora - muestras[0].t > VENTANA_MS) muestras.shift();
        const primera = muestras[0];
        const segundos = (ahora - primera.t) / 1000;
        const speed = segundos > 0 ? (enviado - primera.enviado) / segundos : 0;
        const pct = total > 0 ? (enviado / total) * 100 : 100;
        const eta = speed > 0 ? (total - enviado) / speed : Infinity;
        fill.style.width = pct.toFixed(1) + '%';
        pctLabel.textContent = pct.toFixed(0) + '% (' + formatBytes(enviado) + ' / ' + formatBytes(total) + ')';
        speedLabel.textContent = speed > 0 ? formatBytes(speed) + '/s' : '';
        etaLabel.textContent = pct >= 100 ? 'Finalizando…' : 'Tiempo estimado: ' + formatTime(eta);
      }
    };
  }

  // Envío del formulario en una sola petición: lo usan los enlaces para recibir
  // archivos, donde quien sube no tiene cuenta a la que ligar una subida a medias.
  function prepararSubida(form) {
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      const boton = document.getElementById('upload-btn');
      const progreso = crearProgreso();
      boton.disabled = true;

      const formData = new FormData(form);
      const xhr = new XMLHttpRequest();
      // Sin límite de tiempo: el valor por defecto ya es 0, pero dejarlo
      // escrito evita que alguien "arregle" una subida larga poniendo aquí un
      // número. El servidor tampoco corta (gunicorn arranca con --timeout 0).
      xhr.timeout = 0;
      xhr.upload.addEventListener('progress', function (evt) {
        if (evt.lengthComputable) progreso.pintar(evt.loaded, evt.total);
      });
      xhr.addEventListener('load', function () {
        if (xhr.status >= 200 && xhr.status < 400) {
          window.location.href = JSON.parse(xhr.responseText).url;
          return;
        }
        boton.disabled = false;
        // 413 es el rechazo por tamaño del propio servidor: merece un mensaje
        // concreto, porque "error al subir" tras diez minutos de barra no dice
        // nada de qué hacer a continuación.
        progreso.mensaje(xhr.status === 413
          ? 'El archivo supera el límite de subida del servidor.'
          : 'Error al subir el archivo (código ' + xhr.status + ').');
      });
      xhr.addEventListener('error', function () {
        boton.disabled = false;
        progreso.mensaje('Error de red durante la subida.');
      });
      xhr.open('POST', form.action, true);
      xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
      xhr.send(formData);
    });
  }

  // ── Subida por trozos, que sobrevive a los cortes ──────────────────────────
  // Protocolo en subidas.py. Repetir cualquier paso es seguro, así que ante un
  // fallo de red se espera, se pregunta por dónde iba y se continúa.
  const ESPERAS_REINTENTO_S = [1, 2, 5, 10, 20, 30];

  function esperar(segundos) {
    return new Promise(function (listo) { setTimeout(listo, segundos * 1000); });
  }

  // Una petición a la API de subidas. Rechaza con `definitivo` cuando el
  // servidor ha contestado que no: reintentar daría lo mismo.
  function pedirSubida(metodo, url, cuerpo, alAvanzar) {
    return new Promise(function (listo, fallo) {
      const xhr = new XMLHttpRequest();
      xhr.open(metodo, url, true);
      xhr.setRequestHeader('X-CSRFToken', tokenCsrf());
      if (!(cuerpo instanceof Blob)) xhr.setRequestHeader('Content-Type', 'application/json');
      else xhr.setRequestHeader('Content-Type', 'application/octet-stream');
      if (alAvanzar) {
        xhr.upload.addEventListener('progress', function (evt) { alAvanzar(evt.loaded); });
      }
      xhr.addEventListener('error', function () { fallo(new Error('Sin conexión')); });
      xhr.addEventListener('load', function () {
        let datos = null;
        try { datos = JSON.parse(xhr.responseText); } catch (err) { /* no es de la API */ }
        if (xhr.status >= 200 && xhr.status < 300 && datos) {
          listo(datos);
          return;
        }
        const error = new Error((datos && datos.error) || (xhr.status < 400
          ? 'La sesión ha caducado. Vuelve a entrar y elige el mismo archivo para continuar.'
          : 'Error al subir el archivo (código ' + xhr.status + ').'));
        // 502-504 los da el proxy mientras la aplicación se reinicia, y 409 es
        // que lo recibido no llega a donde creíamos: se vuelve a preguntar.
        error.definitivo = [409, 502, 503, 504].indexOf(xhr.status) === -1;
        fallo(error);
      });
      xhr.send(cuerpo instanceof Blob ? cuerpo : (cuerpo ? JSON.stringify(cuerpo) : null));
    });
  }

  function prepararSubidaPorTrozos(form) {
    const boton = document.getElementById('upload-btn');
    const claveDe = function (f) { return f.name + '|' + f.size + '|' + f.lastModified; };
    // Lo ya subido en esta página: si el tercero falla y se vuelve a pulsar,
    // los dos primeros no se duplican.
    const hechos = new Set();
    let subiendo = false;

    window.addEventListener('beforeunload', function (e) {
      if (subiendo) e.preventDefault();
    });

    // Repite `paso` hasta que salga o el servidor diga que no.
    const insistir = async function (paso, progreso) {
      for (let intento = 0; ; intento++) {
        try {
          return await paso(intento);
        } catch (error) {
          if (error.definitivo) throw error;
          const segundos = ESPERAS_REINTENTO_S[Math.min(intento, ESPERAS_REINTENTO_S.length - 1)];
          progreso.mensaje('Conexión interrumpida. Reintentando…');
          await esperar(segundos);
          progreso.reiniciar();
        }
      }
    };

    const subirUno = async function (archivo, ajustes, progreso, previos, total, cierre) {
      const base = form.dataset.urlSubidas;
      const abierta = await insistir(function () {
        return pedirSubida('POST', base, Object.assign({
          nombre: archivo.name, tamano: archivo.size, huella: claveDe(archivo)
        }, ajustes));
      }, progreso);
      const url = base + '/' + abierta.id;
      let recibido = abierta.recibido;
      progreso.reiniciar();
      progreso.pintar(previos + recibido, total);

      while (recibido < archivo.size) {
        recibido = await insistir(async function (intento) {
          // Tras un fallo no se sabe cuánto llegó: lo dice el servidor.
          if (intento > 0) recibido = (await pedirSubida('GET', url)).recibido;
          if (recibido >= archivo.size) return recibido;
          const trozo = archivo.slice(recibido, recibido + abierta.trozo);
          const desde = recibido;
          const datos = await pedirSubida('PATCH', url + '?desde=' + desde, trozo, function (n) {
            progreso.pintar(previos + desde + n, total);
          });
          return datos.recibido;
        }, progreso);
      }

      // Cifrar un archivo grande lleva su tiempo. Si la conexión se corta
      // mientras tanto, el servidor sigue y aquí solo hay que volver a preguntar.
      let fin;
      do {
        fin = await insistir(function () { return pedirSubida('POST', url + '/terminar' + cierre); }, progreso);
        if (fin.estado !== 'hecha') {
          progreso.mensaje('Finalizando…');
          await esperar(3);
        }
      } while (fin.estado !== 'hecha');
      return fin.url;
    };

    form.addEventListener('submit', async function (e) {
      e.preventDefault();
      const archivos = Array.from(document.getElementById('file-input').files);
      const pendientes = archivos.filter(function (f) { return !hechos.has(claveDe(f)); });
      const datos = new FormData(form);
      const ajustes = {
        visibilidad: datos.get('visibility'),
        compartidos: datos.getAll('shared_users'),
        carpeta: datos.get('carpeta') || ''
      };
      const total = pendientes.reduce(function (suma, f) { return suma + f.size; }, 0);
      const progreso = crearProgreso();
      let previos = 0;
      let destino = '/';
      let actual = null;
      boton.disabled = true;
      subiendo = true;
      try {
        for (let i = 0; i < pendientes.length; i++) {
          actual = pendientes[i];
          // El último lleva el recuento, para el aviso de la página siguiente.
          const cierre = i === pendientes.length - 1 ? '?total=' + archivos.length : '';
          destino = await subirUno(actual, ajustes, progreso, previos, total, cierre);
          hechos.add(claveDe(actual));
          previos += actual.size;
        }
        subiendo = false;
        window.location.href = destino;
      } catch (error) {
        subiendo = false;
        boton.disabled = false;
        const texto = error.message;
        progreso.mensaje(texto.indexOf('«') === -1 && actual ? actual.name + ': ' + texto : texto);
      }
    });
  }

  // ── Cabecera: reloj ────────────────────────────────────────────────────────
  function iniciarReloj(caja) {
    const pintar = function () { caja.textContent = new Date().toLocaleString(); };
    pintar();
    setInterval(pintar, 1000);
  }

  // ── Pie: barra de conexión ─────────────────────────────────────────────────
  // Lo que se mide es el camino entre ESTE navegador y el servidor, no la
  // conexión a internet del servidor. Los resultados de la prueba de velocidad
  // se guardan en sessionStorage para que no se pierdan al cambiar de página,
  // y la prueba solo arranca al pulsar el botón: hacerla sola en cada página
  // gastaría megas de datos móviles a quien entre desde fuera.
  const CLAVE_VELOCIDAD = 'httpWebServer.velocidad';

  function textoMbps(mbps) {
    return mbps >= 100 ? mbps.toFixed(0) : mbps.toFixed(1);
  }

  function tokenCsrf() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.content : '';
  }

  // Mediana de varias idas y vueltas: una sola es muy sensible a que el
  // navegador esté abriendo la conexión o haciendo otra cosa en ese momento.
  function medirLatencia(url) {
    const tiempos = [];
    const una = function () {
      const inicio = performance.now();
      return fetch(url, {cache: 'no-store', credentials: 'same-origin'}).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        tiempos.push(performance.now() - inicio);
      });
    };
    return una().then(una).then(una).then(function () {
      tiempos.sort(function (x, y) { return x - y; });
      return tiempos[1];
    });
  }

  // ── Prueba de velocidad (modal) ────────────────────────────────────────────
  // Como las de los medidores públicos: cada fase dura un tiempo fijo en vez
  // de mover un tamaño fijo, la aguja enseña la velocidad del último segundo y
  // el resultado descarta el arranque. Antes se medía una sola petición de ~2 s
  // y el arranque de TCP y el primer byte pesaban tanto que en local salían
  // cifras absurdas (3 Mbps de descarga contra 600 de subida).
  //
  // Un solo flujo, no varios en paralelo: dentro de una LAN un flujo TCP llena
  // el enlace de sobra, y más solo quitarían sitio a los demás.
  const SEGUNDOS_FASE = 10;
  // El primer tramo de cada fase no cuenta para el resultado: ahí TCP todavía
  // está abriendo la ventana y el tamaño de las peticiones aún se está ajustando.
  const SEGUNDOS_CALENTAMIENTO = 2;
  const MUESTRAS_PING = 20;
  // Cada petición se dimensiona para durar ~1 s: si fuesen más cortas, el coste
  // de abrir cada una se comería la medida; más largas, y cortar la última al
  // acabar la fase desperdiciaría tráfico.
  const SEGUNDOS_POR_PETICION = 1;
  const BYTES_PRIMERA_PETICION = 1024 * 1024;
  const BYTES_PETICION_MINIMA = 64 * 1024;
  const INTERVALO_MUESTREO_MS = 100;
  const VENTANA_LECTURA_MS = 1000;
  // La escala del indicador es logarítmica hasta 1 Gbps: así 5 Mbps en wifi y
  // 900 Mbps por cable se leen los dos sin que uno quede pegado al cero.
  const MBPS_FONDO_ESCALA = 1000;

  function mbpsDe(bytes, segundos) {
    return segundos > 0 ? (bytes * 8) / segundos / 1e6 : 0;
  }

  function fraccionEscala(mbps) {
    return Math.min(1, Math.log10(1 + Math.max(0, mbps)) / Math.log10(1 + MBPS_FONDO_ESCALA));
  }

  function errorCancelada() {
    const e = new Error('Prueba cancelada');
    e.cancelada = true;
    return e;
  }

  // Ping al servidor repetido; devuelve la mediana y el jitter (diferencia
  // media entre pings consecutivos, que es como lo cuentan los medidores).
  function medirPing(url, senal, alProgreso) {
    const tiempos = [];
    const una = function () {
      const inicio = performance.now();
      return fetch(url, {cache: 'no-store', credentials: 'same-origin', signal: senal})
        .then(function (r) {
          if (!r.ok) throw new Error('HTTP ' + r.status);
          tiempos.push(performance.now() - inicio);
          alProgreso(tiempos[tiempos.length - 1], tiempos.length / MUESTRAS_PING);
          return tiempos.length < MUESTRAS_PING ? una() : null;
        });
    };
    return una().then(function () {
      const orden = tiempos.slice().sort(function (x, y) { return x - y; });
      let jitter = 0;
      for (let i = 1; i < tiempos.length; i++) jitter += Math.abs(tiempos[i] - tiempos[i - 1]);
      return {ping: orden[Math.floor(orden.length / 2)], jitter: jitter / (tiempos.length - 1)};
    });
  }

  // Una petición de descarga que va sumando los bytes según llegan, no al
  // final: así la aguja se mueve también dentro de cada petición.
  function peticionDescarga(url) {
    return function (tamano, sumar) {
      const controlador = new AbortController();
      const promesa = fetch(url + '?bytes=' + tamano, {
        cache: 'no-store', credentials: 'same-origin', signal: controlador.signal
      }).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        const lector = r.body.getReader();
        const leer = function () {
          return lector.read().then(function (parte) {
            if (parte.done) return null;
            sumar(parte.value.byteLength);
            return leer();
          });
        };
        return leer();
      });
      return {promesa: promesa, cancelar: function () { controlador.abort(); }};
    };
  }

  // XMLHttpRequest y no fetch: fetch no informa del progreso de lo que se
  // envía, y sin eso la subida solo se vería a saltos de una petición entera.
  function peticionSubida(url, cuerpo) {
    return function (tamano, sumar) {
      const xhr = new XMLHttpRequest();
      let contados = 0;
      const promesa = new Promise(function (resolver, rechazar) {
        xhr.open('POST', url, true);
        xhr.setRequestHeader('Content-Type', 'application/octet-stream');
        xhr.setRequestHeader('X-CSRFToken', tokenCsrf());
        xhr.upload.onprogress = function (e) {
          sumar(e.loaded - contados);
          contados = e.loaded;
        };
        xhr.onload = function () {
          if (xhr.status < 200 || xhr.status >= 300) {
            rechazar(new Error('HTTP ' + xhr.status));
            return;
          }
          sumar(tamano - contados);
          contados = tamano;
          resolver();
        };
        xhr.onerror = function () { rechazar(new Error('Error de red')); };
        xhr.onabort = function () { rechazar(errorCancelada()); };
        xhr.send(cuerpo.subarray(0, tamano));
      });
      return {promesa: promesa, cancelar: function () { xhr.abort(); }};
    };
  }

  // Encadena peticiones durante SEGUNDOS_FASE, ajustando el tamaño de cada una
  // a la velocidad de la anterior. Cada INTERVALO_MUESTREO_MS informa de la
  // velocidad del último segundo; al acabar resuelve con la media desde el
  // fin del calentamiento.
  function medirFase(lanzar, maximo, senal, alProgreso) {
    return new Promise(function (resolver, rechazar) {
      const inicio = performance.now();
      const fin = inicio + SEGUNDOS_FASE * 1000;
      const muestras = [{t: inicio, bytes: 0}];
      let total = 0;
      let tamano = Math.min(BYTES_PRIMERA_PETICION, maximo);
      let base = null;
      let enCurso = null;
      let terminada = false;

      const sumar = function (n) { total += n; };

      const acabar = function (error) {
        if (terminada) return;
        terminada = true;
        clearInterval(reloj);
        senal.removeEventListener('abort', alCancelar);
        if (enCurso) enCurso.cancelar();
        if (error) {
          rechazar(error);
          return;
        }
        const desde = base || {t: inicio, bytes: 0};
        resolver(mbpsDe(total - desde.bytes, (performance.now() - desde.t) / 1000));
      };
      const alCancelar = function () { acabar(errorCancelada()); };

      const muestrear = function () {
        const ahora = performance.now();
        muestras.push({t: ahora, bytes: total});
        // Se deja como primera la muestra más reciente con al menos un
        // segundo de antigüedad: la lectura es la del último segundo.
        while (muestras.length > 2 && ahora - muestras[1].t >= VENTANA_LECTURA_MS) muestras.shift();
        if (!base && ahora - inicio >= SEGUNDOS_CALENTAMIENTO * 1000) base = {t: ahora, bytes: total};
        const lectura = mbpsDe(total - muestras[0].bytes, (ahora - muestras[0].t) / 1000);
        alProgreso(lectura, Math.min(1, (ahora - inicio) / (fin - inicio)));
        if (ahora >= fin) acabar();
      };
      const reloj = setInterval(muestrear, INTERVALO_MUESTREO_MS);
      senal.addEventListener('abort', alCancelar);

      const siguiente = function () {
        if (terminada) return;
        const t0 = performance.now();
        const antes = total;
        enCurso = lanzar(tamano, sumar);
        enCurso.promesa.then(function () {
          const porSegundo = (total - antes) / Math.max((performance.now() - t0) / 1000, 0.001);
          tamano = Math.round(Math.max(BYTES_PETICION_MINIMA,
            Math.min(maximo, porSegundo * SEGUNDOS_POR_PETICION)));
          siguiente();
        }, function (error) { acabar(error); });
      };
      siguiente();
    });
  }

  function iniciarPruebaVelocidad(barra, alTerminar) {
    const overlay = document.getElementById('speed-overlay');
    if (!overlay) return null;
    const gauge = document.getElementById('speed-gauge');
    const arco = document.getElementById('speed-arc');
    const valor = document.getElementById('speed-valor');
    const unidad = document.getElementById('speed-unidad');
    const fase = document.getElementById('speed-fase');
    const progreso = document.getElementById('speed-progreso');
    const celdaPing = document.getElementById('speed-ping');
    const celdaJitter = document.getElementById('speed-jitter');
    const celdaBajada = document.getElementById('speed-bajada');
    const celdaSubida = document.getElementById('speed-subida');
    const repetir = document.getElementById('speed-repetir');
    let controlador = null;

    const pintar = function (nombreFase, texto, numero, textoUnidad, fraccionAguja, avance) {
      gauge.className = 'speed-gauge' + (nombreFase ? ' fase-' + nombreFase : '');
      fase.textContent = texto;
      valor.textContent = numero;
      unidad.textContent = textoUnidad;
      arco.setAttribute('stroke-dashoffset', String(100 - fraccionAguja * 100));
      // Con el extremo redondeado, un arco de longitud cero aún pinta un punto
      // al final de la escala, como si marcase 1000.
      arco.style.visibility = fraccionAguja > 0 ? 'visible' : 'hidden';
      progreso.style.width = (avance * 100).toFixed(1) + '%';
    };

    // Lo que puede subir este cliente lo dice el servidor según el límite de
    // subida y su IP; si no contesta se usa un tope prudente.
    const leerLimites = function (senal) {
      return fetch(barra.dataset.estadoUrl, {cache: 'no-store', credentials: 'same-origin', signal: senal})
        .then(function (r) { return r.ok ? r.json() : null; })
        .catch(function (e) { if (e.name === 'AbortError') throw errorCancelada(); return null; });
    };

    const empezar = function () {
      if (controlador) controlador.abort();
      const propio = new AbortController();
      controlador = propio;
      const senal = propio.signal;
      const resultado = {};
      repetir.disabled = true;
      celdaPing.textContent = celdaJitter.textContent = '--';
      celdaBajada.textContent = celdaSubida.textContent = '--';
      pintar('', 'Preparando…', '--', 'Mbps', 0, 0);

      leerLimites(senal)
        .then(function (limites) {
          resultado.maxBajada = limites ? limites.maxDescargaBytes : 8 * 1024 * 1024;
          resultado.maxSubida = limites ? limites.maxSubidaBytes : 8 * 1024 * 1024;
          return medirPing(barra.dataset.pingUrl, senal, function (ms, avance) {
            pintar('', 'Midiendo latencia…', Math.round(ms), 'ms', 0, avance);
          });
        })
        .then(function (r) {
          celdaPing.textContent = Math.round(r.ping) + ' ms';
          celdaJitter.textContent = r.jitter.toFixed(1) + ' ms';
          return medirFase(peticionDescarga(barra.dataset.descargaUrl), resultado.maxBajada, senal,
            function (mbps, avance) {
              pintar('bajada', 'Midiendo descarga…', textoMbps(mbps), 'Mbps', fraccionEscala(mbps), avance);
            });
        })
        .then(function (mbps) {
          resultado.bajada = textoMbps(mbps) + ' Mbps';
          celdaBajada.textContent = resultado.bajada;
          // Se reserva una vez y cada petición envía un trozo: crear un buffer
          // nuevo por petición generaría basura de decenas de MB por segundo.
          const cuerpo = new Uint8Array(resultado.maxSubida);
          return medirFase(peticionSubida(barra.dataset.subidaUrl, cuerpo), resultado.maxSubida, senal,
            function (mbps, avance) {
              pintar('subida', 'Midiendo subida…', textoMbps(mbps), 'Mbps', fraccionEscala(mbps), avance);
            });
        })
        .then(function (mbps) {
          resultado.subida = textoMbps(mbps) + ' Mbps';
          celdaSubida.textContent = resultado.subida;
          pintar('', 'Prueba terminada', 'Listo', '', 0, 1);
          alTerminar({bajada: resultado.bajada, subida: resultado.subida});
        })
        .catch(function (error) {
          if (error && (error.cancelada || error.name === 'AbortError')) return;
          pintar('', 'La prueba ha fallado: ' + (error && error.message ? error.message : 'error'),
            '--', '', 0, 0);
        })
        .finally(function () {
          if (controlador === propio) {
            controlador = null;
            repetir.disabled = false;
          }
        });
    };

    // Cerrar el modal corta la prueba: si no, seguiría moviendo megas de
    // fondo sin que nadie la mire.
    overlay.addEventListener('modal-cerrado', function () {
      if (controlador) controlador.abort();
    });
    repetir.addEventListener('click', empezar);

    return {
      abrir: function () {
        openModal('speed-overlay');
        if (!controlador) empezar();
      }
    };
  }

  function iniciarBarraRed(barra) {
    const ping = document.getElementById('net-ping');
    const bajada = document.getElementById('net-down');
    const subida = document.getElementById('net-up');
    const uptime = document.getElementById('net-uptime');
    const disco = document.getElementById('net-disco');
    const boton = document.getElementById('net-medir');
    const punto = document.getElementById('estado-dot');

    const actualizarPing = function () {
      medirLatencia(barra.dataset.pingUrl)
        .then(function (ms) {
          ping.textContent = Math.round(ms) + ' ms';
          if (punto) punto.className = 'dot dot-ok';
        })
        .catch(function () {
          ping.textContent = 'sin conexión';
          if (punto) punto.className = 'dot dot-error';
        });
    };
    actualizarPing();
    setInterval(actualizarPing, 60000);

    if (!barra.dataset.estadoUrl) return;

    const actualizarEstado = function () {
      fetch(barra.dataset.estadoUrl, {cache: 'no-store', credentials: 'same-origin'})
        .then(function (r) { return r.json(); })
        .then(function (d) {
          uptime.textContent = d.enMarcha;
          disco.textContent = d.discoLibre || 'desconocido';
        })
        .catch(function () { /* La barra se queda en "--": no merece aviso. */ });
    };
    actualizarEstado();
    setInterval(actualizarEstado, 60000);

    try {
      const guardado = JSON.parse(sessionStorage.getItem(CLAVE_VELOCIDAD) || 'null');
      if (guardado) {
        bajada.textContent = guardado.bajada;
        subida.textContent = guardado.subida;
      }
    } catch (e) { /* sessionStorage bloqueado o JSON viejo: se mide de nuevo. */ }

    const prueba = iniciarPruebaVelocidad(barra, function (r) {
      bajada.textContent = r.bajada;
      subida.textContent = r.subida;
      try {
        sessionStorage.setItem(CLAVE_VELOCIDAD, JSON.stringify(r));
      } catch (e) { /* Sin almacenamiento solo se pierde el recuerdo. */ }
    });
    if (prueba) boton.addEventListener('click', prueba.abrir);
  }

  // ── Tooltips ───────────────────────────────────────────────────────────────
  // El tooltip nativo del atributo title no admite CSS: sale con el estilo del
  // sistema operativo, tarda casi un segundo y desentona con el tema oscuro.
  // Se sustituye por uno propio que sigue leyendo el mismo title, así las
  // plantillas no cambian. Va con position: fixed y colgado del body porque
  // las filas de la tabla viven dentro de un contenedor con scroll que
  // recortaría un ::after posicionado dentro del botón.
  const TOOLTIP_RETARDO_MS = 250;
  const TOOLTIP_SEPARACION_PX = 8;
  const TOOLTIP_MARGEN_PX = 6;

  function crearGestorTooltips() {
    const tooltip = document.createElement('div');
    tooltip.className = 'tooltip';
    tooltip.setAttribute('role', 'tooltip');
    tooltip.setAttribute('aria-hidden', 'true');
    document.body.appendChild(tooltip);

    let ancla = null;
    let temporizador = null;

    function colocar() {
      const caja = ancla.getBoundingClientRect();
      const ancho = tooltip.offsetWidth;
      const alto = tooltip.offsetHeight;
      const centro = caja.left + caja.width / 2;

      // Arriba por defecto; abajo si no cabe (primera fila pegada al borde).
      let top = caja.top - alto - TOOLTIP_SEPARACION_PX;
      let lado = 'arriba';
      if (top < TOOLTIP_MARGEN_PX) {
        top = caja.bottom + TOOLTIP_SEPARACION_PX;
        lado = 'abajo';
      }
      const maxLeft = window.innerWidth - ancho - TOOLTIP_MARGEN_PX;
      const left = Math.max(TOOLTIP_MARGEN_PX, Math.min(centro - ancho / 2, maxLeft));

      tooltip.dataset.lado = lado;
      tooltip.style.top = Math.round(top) + 'px';
      tooltip.style.left = Math.round(left) + 'px';
      // La flecha apunta al centro del botón aunque el globo se haya
      // desplazado para no salirse de la ventana.
      tooltip.style.setProperty('--flecha-x', Math.round(centro - left) + 'px');
    }

    function mostrar(elemento) {
      const texto = elemento.getAttribute('title');
      if (!texto) return;
      // El title se aparta mientras el globo está abierto: si sigue puesto,
      // el navegador pinta su propio tooltip encima del nuestro.
      elemento.dataset.tooltip = texto;
      elemento.removeAttribute('title');
      ancla = elemento;
      tooltip.textContent = texto;
      colocar();
      tooltip.classList.add('visible');
    }

    function ocultar() {
      clearTimeout(temporizador);
      temporizador = null;
      if (!ancla) return;
      ancla.setAttribute('title', ancla.dataset.tooltip);
      delete ancla.dataset.tooltip;
      ancla = null;
      tooltip.classList.remove('visible');
    }

    function programar(elemento) {
      if (elemento === ancla) return;
      // Si ya había uno abierto se pasa al siguiente sin esperar: recorrer la
      // fila de iconos con el ratón no debe hacer parpadear el globo.
      const yaAbierto = ancla !== null;
      ocultar();
      if (yaAbierto) {
        mostrar(elemento);
      } else {
        temporizador = setTimeout(function () { mostrar(elemento); }, TOOLTIP_RETARDO_MS);
      }
    }

    return { programar: programar, ocultar: ocultar };
  }

  function iniciarTooltips() {
    const gestor = crearGestorTooltips();

    // pointerover y no mouseover: en táctil el toque emula un hover que
    // dejaría el globo abierto sin forma de quitarlo.
    document.addEventListener('pointerover', function (e) {
      if (e.pointerType !== 'mouse') return;
      const elemento = e.target.closest('[title]');
      if (elemento) gestor.programar(elemento);
    });
    document.addEventListener('pointerout', function (e) {
      if (e.pointerType !== 'mouse') return;
      const desde = e.target.closest('[title], [data-tooltip]');
      // Pasar del botón a su propio icono SVG también dispara pointerout.
      if (desde && e.relatedTarget && desde.contains(e.relatedTarget)) return;
      gestor.ocultar();
    });
    // Con teclado solo se muestra cuando el foco es visible, no tras un clic.
    document.addEventListener('focusin', function (e) {
      const elemento = e.target.closest('[title]');
      if (elemento && elemento.matches(':focus-visible')) gestor.programar(elemento);
    });
    document.addEventListener('focusout', gestor.ocultar);
    document.addEventListener('pointerdown', gestor.ocultar);
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') gestor.ocultar();
    });
    // En captura para enterarse también del scroll del contenedor de la tabla.
    window.addEventListener('scroll', gestor.ocultar, true);
    window.addEventListener('resize', gestor.ocultar);
  }

  // ── Enganches ──────────────────────────────────────────────────────────────
  // ── Vista de archivos: lista o bloques ─────────────────────────────────────
  // La elección se guarda en el navegador y no en el servidor: es una
  // preferencia de pantalla, y un mismo usuario puede querer bloques en el
  // móvil y lista en el escritorio.
  const CLAVE_VISTA = 'vistaArchivos';
  const VISTAS_VALIDAS = ['lista', 'bloques'];

  function leerVistaGuardada() {
    try {
      const vista = window.localStorage.getItem(CLAVE_VISTA);
      return VISTAS_VALIDAS.indexOf(vista) !== -1 ? vista : 'lista';
    } catch (err) {
      // Navegación privada o almacenamiento bloqueado: se usa la vista por
      // defecto, que es la que ya viene pintada.
      return 'lista';
    }
  }

  function aplicarVista(vista) {
    const contenedor = document.getElementById('files-view');
    if (!contenedor || VISTAS_VALIDAS.indexOf(vista) === -1) return;
    contenedor.dataset.vista = vista;
    document.querySelectorAll('[data-action="vista"]').forEach(function (boton) {
      boton.setAttribute('aria-pressed', boton.dataset.vista === vista ? 'true' : 'false');
    });
  }

  function cambiarVista(vista) {
    aplicarVista(vista);
    try {
      window.localStorage.setItem(CLAVE_VISTA, vista);
    } catch (err) {
      // Sin almacenamiento la vista cambia igual; solo no se recuerda.
    }
  }

  // ── HTTPS: ¿se fía este aparato del certificado? ───────────────────────────
  // Solo el navegador del propio aparato puede contestarlo: el servidor no sabe
  // qué CA tiene instalada cada móvil. Se abre una conexión cifrada al puerto
  // HTTPS; si el navegador no se fía del certificado, el fetch falla igual que
  // fallaría al navegar. 'no-cors' porque no hace falta leer la respuesta: que
  // la conexión TLS se complete ya es la prueba.
  function comprobarAparato(caja) {
    const resultado = caja.querySelector('[data-resultado]');
    const controlador = new AbortController();
    // Sin tope, un puerto filtrado por un firewall dejaría el mensaje de
    // "comprobando" para siempre.
    const temporizador = setTimeout(function () { controlador.abort(); }, 8000);
    const pintar = function (ok, texto) {
      resultado.className = 'flash ' + (ok ? 'flash-success' : 'flash-error');
      resultado.textContent = texto;
    };
    fetch(caja.dataset.url, {mode: 'no-cors', cache: 'no-store', signal: controlador.signal})
      .then(function () {
        pintar(true, 'Este aparato se fía del certificado: la conexión cifrada se ha completado sin avisos.');
      })
      .catch(function () {
        pintar(false, 'Este aparato todavía no se fía del certificado, o el puerto HTTPS no llega ' +
          '(firewall). Instala la CA y vuelve a comprobar.');
      })
      .finally(function () { clearTimeout(temporizador); });
  }

  // ── Actualizar desde el desplegable de versión ─────────────────────────────
  // La web solo deja la petición: la recoge el vigilante del host en menos de
  // un minuto y ejecuta docker-update.sh, que va dejando la fase en curso. Aquí
  // se sondea ese estado mientras dura. A mitad, el servidor se reinicia y las
  // consultas fallan un rato: eso es lo esperado, no un error.
  //
  // Todo se ve en una ventana (#actualizacion-overlay): primero qué versión hay
  // y qué trae según el CHANGELOG y, al confirmar, la lista de pasos con su barra. Los pasos no se
  // inventan: cada uno lo anuncia docker-update.sh con su fase. Lo único
  // estimado es cuánto avanza la barra DENTRO de un paso, que se acerca a su
  // final sin llegar mientras el servidor no diga que ha pasado al siguiente.
  //
  // `clave` es la fase de docker-update.sh (salvo las dos primeras, que son de
  // la web y del vigilante). `peso`: parte de la barra. `estimado`: segundos
  // típicos, solo para que la barra se mueva dentro del paso.
  const PASOS_ACTUALIZACION = [
    {clave: 'solicitud', texto: 'Enviar la petición al servidor', peso: 2, estimado: 2},
    {clave: 'recogida', texto: 'El vigilante del servidor la recoge', peso: 8, estimado: 30},
    {clave: 'comprobando', texto: 'Comprobar el servidor', peso: 3, estimado: 5},
    {clave: 'copia', texto: 'Copia de seguridad de la base de datos', peso: 5, estimado: 10},
    {clave: 'descargando', texto: 'Descargar la versión nueva', peso: 8, estimado: 15},
    {clave: 'construyendo', texto: 'Construir la imagen', peso: 50, estimado: 150},
    {clave: 'levantando', texto: 'Reiniciar el servidor', peso: 10, estimado: 20},
    {clave: 'esperando', texto: 'Comprobar que la versión nueva responde', peso: 10, estimado: 20},
    {clave: 'correcta', texto: 'Versión nueva en marcha', peso: 4, estimado: 1},
  ];
  const PASO_ACTUALIZACION = {};
  PASOS_ACTUALIZACION.forEach(function (p, i) { PASO_ACTUALIZACION[p.clave] = i; });
  const SONDEO_ACTUALIZACION_MS = 3000;
  // Algo más que la espera máxima del servidor (30 min por defecto): pasado
  // esto sin un resultado, la actualización ya no va a contar nada más.
  const SIN_NOTICIAS_ACTUALIZACION_MS = 35 * 60 * 1000;
  // El vigilante pasa cada 30 s: el doble y algo sin recogerla ya es raro.
  const RECOGIDA_LENTA_MS = 75 * 1000;
  // Margen entre el reloj del contenedor y el del host al comparar fechas.
  const MARGEN_RELOJ_MS = 2000;

  function relojMinutos(ms) {
    const s = Math.max(0, Math.round(ms / 1000));
    return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
  }

  // ── Novedades: el Markdown del CHANGELOG, lo justo para leerlo ─────────────
  // Se montan nodos y no HTML: el texto viene de fuera y así no hay nada que
  // escapar.
  const MARCA_MARKDOWN = /`([^`]+)`|\*\*(.+?)\*\*|\*([^*\s][^*]*)\*|\[([^\]]+)\]\([^)]+\)/;

  function anadirMarkdown(nodo, texto) {
    let resto = texto;
    let m = MARCA_MARKDOWN.exec(resto);
    while (m) {
      nodo.append(resto.slice(0, m.index));
      if (m[1] !== undefined) {
        const codigo = document.createElement('code');
        codigo.textContent = m[1];
        nodo.append(codigo);
      } else if (m[4] !== undefined) {
        anadirMarkdown(nodo, m[4]);
      } else {
        const enfasis = document.createElement(m[2] !== undefined ? 'strong' : 'em');
        anadirMarkdown(enfasis, m[2] !== undefined ? m[2] : m[3]);
        nodo.append(enfasis);
      }
      resto = resto.slice(m.index + m[0].length);
      m = MARCA_MARKDOWN.exec(resto);
    }
    nodo.append(resto);
  }

  // Las líneas se juntan por bloque antes de buscar marcas: el CHANGELOG parte
  // los párrafos a 80 columnas y una negrita puede empezar en una y acabar en
  // la siguiente.
  function bloquesMarkdown(texto) {
    const bloques = [];
    let actual = null;
    texto.split('\n').forEach(function (linea) {
      const limpia = linea.trim();
      const titulo = /^#{3,6}\s+(.*)$/.exec(limpia);
      const vineta = /^(\s*)[-*]\s+(.*)$/.exec(linea);
      if (!limpia) {
        actual = null;
      } else if (titulo) {
        bloques.push({tipo: 'h3', texto: titulo[1]});
        actual = null;
      } else if (vineta) {
        actual = {tipo: 'li', texto: vineta[2], anidado: vineta[1].length >= 2};
        bloques.push(actual);
      } else if (actual) {
        actual.texto += ' ' + limpia;
      } else {
        actual = {tipo: 'p', texto: limpia};
        bloques.push(actual);
      }
    });
    return bloques;
  }

  function pintarMarkdown(texto) {
    const raiz = document.createElement('div');
    raiz.className = 'act-novedad-texto';
    let lista = null;
    bloquesMarkdown(texto).forEach(function (bloque) {
      const nodo = document.createElement(bloque.tipo);
      anadirMarkdown(nodo, bloque.texto);
      if (bloque.tipo !== 'li') {
        lista = null;
        raiz.append(nodo);
        return;
      }
      if (!lista) {
        lista = document.createElement('ul');
        raiz.append(lista);
      }
      if (bloque.anidado) nodo.className = 'anidado';
      lista.append(nodo);
    });
    return raiz;
  }

  function crearNovedad(novedad, abierta) {
    const bloque = document.createElement('details');
    bloque.className = 'act-novedad';
    bloque.open = abierta;
    const titulo = document.createElement('summary');
    const version = document.createElement('strong');
    version.textContent = novedad.version;
    titulo.append(version);
    if (novedad.fecha) {
      const fecha = document.createElement('span');
      fecha.className = 'act-novedad-fecha';
      // Con hora local: solo la fecha se leería como medianoche UTC, y al oeste
      // de Greenwich saldría el día anterior.
      const dia = new Date(novedad.fecha + 'T12:00:00');
      fecha.textContent = isNaN(dia) ? novedad.fecha : dia.toLocaleDateString();
      titulo.append(fecha);
    }
    bloque.append(titulo, pintarMarkdown(novedad.texto || ''));
    return bloque;
  }

  // Lo mínimo que se ve «Comprobando…»: si GitHub contesta al instante, un
  // parpadeo no dice que se haya preguntado de verdad.
  const COMPROBANDO_MINIMO_MS = 600;

  // `el.consultarVersion(forzar)` pregunta por la versión publicada y por el
  // estado del vigilante; cuando acaba ya ha llamado a consultar() de aquí.
  function crearPanelActualizacion(url, el) {
    const versionInicial = el.instalada.textContent.trim();
    const v = {
      instalada: document.getElementById('act-instalada'),
      destino: document.getElementById('act-destino'),
      resumen: document.getElementById('act-resumen'),
      progreso: document.getElementById('act-progreso'),
      barra: document.getElementById('act-barra'),
      relleno: document.getElementById('act-relleno'),
      fase: document.getElementById('act-fase'),
      tiempo: document.getElementById('act-tiempo'),
      pasos: document.getElementById('act-pasos'),
      aviso: document.getElementById('act-aviso'),
      nota: document.getElementById('act-nota'),
      novedadesCaja: document.getElementById('act-novedades-caja'),
      novedades: document.getElementById('act-novedades'),
      comprobar: document.getElementById('act-comprobar'),
      cancelar: document.getElementById('act-cancelar'),
      cerrar: document.getElementById('act-cerrar'),
      confirmar: document.getElementById('act-confirmar'),
      recargar: document.getElementById('act-recargar'),
    };
    // Solo se sigue (y se enseña el resultado de) una actualización vista en
    // esta página: la de hace días no le dice nada a quien abre el desplegable.
    const seg = {
      activo: false,
      desde: null,
      inicio: 0,
      paso: -1,
      inicioPaso: 0,
      duraciones: [],
      resultado: null,
      detalle: '',
      sinRespuesta: false,
      volviendo: false,
      destino: '',
    };
    let ticker = null;
    let sondeo = null;
    // Lo último que contestaron /api/version y /api/actualizacion; null si la
    // consulta falló.
    let publicada = null;
    let canal = null;

    const mostrarBotones = function (visibles) {
      ['cancelar', 'cerrar', 'comprobar', 'confirmar', 'recargar'].forEach(function (nombre) {
        v[nombre].hidden = visibles.indexOf(nombre) === -1;
      });
    };

    const avisar = function (texto) {
      v.aviso.textContent = texto || '';
      v.aviso.hidden = !texto;
    };

    const anotar = function (texto) {
      v.nota.textContent = texto || '';
      v.nota.hidden = !texto;
    };

    const pintarNovedades = function (desplegar) {
      const lista = (publicada && publicada.novedades) || [];
      v.novedadesCaja.hidden = lista.length === 0;
      // La más nueva abierta; las intermedias, a un clic.
      v.novedades.replaceChildren.apply(v.novedades, lista.map(function (novedad, i) {
        return crearNovedad(novedad, desplegar && i === 0);
      }));
    };

    // ── Ventana: comprobar ─────────────────────────────────────────────────
    const pintarComprobando = function () {
      v.instalada.textContent = versionInicial;
      v.destino.textContent = '…';
      v.resumen.textContent = 'Consultando la versión publicada en GitHub…';
      v.progreso.hidden = false;
      v.barra.classList.remove('ok', 'fallo');
      v.barra.classList.add('indeterminada');
      v.barra.removeAttribute('aria-valuenow');
      v.relleno.style.width = '';
      v.fase.textContent = 'Comprobando…';
      v.tiempo.textContent = '';
      v.pasos.replaceChildren();
      v.novedadesCaja.hidden = true;
      avisar('');
      anotar('');
      mostrarBotones(['cerrar']);
    };

    // ── Ventana: qué hay y qué trae ────────────────────────────────────────
    const pintarSinNueva = function (destino, resumen) {
      v.destino.textContent = destino;
      v.resumen.textContent = resumen;
      avisar('');
      anotar('');
      mostrarBotones(['cerrar', 'comprobar']);
    };

    const pintarSinVigilante = function () {
      v.resumen.textContent = 'Hay una versión nueva, pero ahora no se puede instalar desde aquí.';
      avisar(canal
        ? 'El vigilante de actualizaciones del servidor no da señales. En el servidor, por ' +
          'SSH: ./docker-update.sh. Eso lo deja instalado para las siguientes.'
        : 'No se pudo consultar el estado del vigilante de actualizaciones.');
      anotar('');
      mostrarBotones(['cerrar', 'comprobar']);
    };

    const pintarConfirmar = function () {
      const destino = publicada.ultima;
      const ultimo = canal.ultimo;
      v.resumen.textContent = 'Se descargará la versión ' + destino + ', se reconstruirá y se ' +
        'reiniciará el servidor. Durante unos minutos no se podrá usar.';
      avisar(ultimo && ultimo.estado === 'fallo'
        ? 'La última actualización pedida desde la web falló (código ' + ultimo.codigo + '). ' +
          (ultimo.detalle || '')
        : '');
      anotar('Antes se hace una copia de la base de datos. Si la versión nueva no arranca, ' +
        'el servidor vuelve solo a la anterior.');
      v.confirmar.disabled = false;
      v.confirmar.textContent = 'Actualizar a la ' + destino;
      mostrarBotones(['cancelar', 'comprobar', 'confirmar']);
    };

    const pintarInfo = function () {
      v.instalada.textContent = versionInicial;
      v.progreso.hidden = true;
      pintarNovedades(true);
      if (!publicada || !publicada.ultima) {
        pintarSinNueva('?', 'No se pudo consultar la versión publicada en GitHub.');
        return;
      }
      if (publicada.al_dia) {
        pintarSinNueva(publicada.ultima, 'Tienes la última versión publicada.');
        return;
      }
      v.destino.textContent = publicada.ultima;
      if (canal && canal.vigilanteActivo) pintarConfirmar();
      else pintarSinVigilante();
    };

    // ── Seguimiento ────────────────────────────────────────────────────────
    const irAPaso = function (indice) {
      if (indice <= seg.paso) return;
      const ahora = Date.now();
      // Los pasos que el servidor se salta se dan por hechos sin tiempo propio.
      for (let i = Math.max(seg.paso, 0); i < indice; i++) {
        if (seg.duraciones[i] === undefined) {
          seg.duraciones[i] = i === seg.paso ? ahora - seg.inicioPaso : null;
        }
      }
      seg.paso = indice;
      seg.inicioPaso = ahora;
    };

    const porcentaje = function () {
      if (seg.resultado === 'ok') return 100;
      const total = PASOS_ACTUALIZACION.reduce(function (s, p) { return s + p.peso; }, 0);
      let hecho = 0;
      for (let i = 0; i < seg.paso; i++) hecho += PASOS_ACTUALIZACION[i].peso;
      const paso = PASOS_ACTUALIZACION[seg.paso];
      if (paso) {
        const t = (Date.now() - seg.inicioPaso) / 1000;
        hecho += paso.peso * Math.min(0.92, 1 - Math.exp(-t / paso.estimado));
      }
      return Math.min(99, Math.round((hecho / total) * 100));
    };

    const textoFase = function () {
      if (seg.resultado === 'ok') return 'Actualizado a la versión ' + seg.detalle + '.';
      if (seg.resultado === 'fallo') return 'La actualización falló.';
      if (seg.volviendo) return 'La versión nueva no arrancó: volviendo a la anterior…';
      if (seg.sinRespuesta) return 'Reiniciando: el servidor no responde mientras tanto…';
      const paso = PASOS_ACTUALIZACION[seg.paso];
      return paso ? paso.texto + '…' : '';
    };

    const crearPaso = function (paso, i) {
      const li = document.createElement('li');
      const hecho = i < seg.paso || (i === seg.paso && seg.resultado === 'ok');
      const enCurso = i === seg.paso && !seg.resultado;
      const fallido = i === seg.paso && seg.resultado === 'fallo';
      li.className = hecho ? 'hecho' : enCurso ? 'actual' : fallido ? 'fallo' : 'pendiente';
      const texto = document.createElement('span');
      texto.textContent = paso.texto;
      const tiempo = document.createElement('span');
      tiempo.className = 'act-paso-tiempo';
      const dur = enCurso ? Date.now() - seg.inicioPaso : seg.duraciones[i];
      if (dur) tiempo.textContent = relojMinutos(dur);
      li.append(texto, tiempo);
      return li;
    };

    // El desplegable también dice cómo va, y pinchándolo reabre la ventana.
    const pintarPanel = function () {
      el.progreso.hidden = false;
      el.progreso.className = 'version-progreso' +
        (seg.resultado ? ' version-progreso-' + seg.resultado : '');
      el.progreso.textContent = textoFase();
      el.progreso.setAttribute('role', 'button');
      el.progreso.tabIndex = 0;
      el.progreso.title = 'Ver el progreso';
    };

    const pintarProgreso = function () {
      const pct = porcentaje();
      v.barra.classList.remove('indeterminada');
      v.barra.classList.toggle('ok', seg.resultado === 'ok');
      v.barra.classList.toggle('fallo', seg.resultado === 'fallo' || seg.volviendo);
      v.barra.setAttribute('aria-valuenow', String(pct));
      v.relleno.style.width = (seg.resultado === 'fallo' ? 100 : pct) + '%';
      v.fase.textContent = textoFase();
      const total = seg.resultado
        ? seg.duraciones.reduce(function (a, d) { return a + (d || 0); }, 0)
        : Date.now() - seg.inicio;
      v.tiempo.textContent = (seg.resultado ? '' : pct + ' % · ') + relojMinutos(total);
      v.pasos.replaceChildren.apply(v.pasos, PASOS_ACTUALIZACION.map(crearPaso));
      pintarPanel();
    };

    const pintarModoProgreso = function () {
      v.instalada.textContent = versionInicial;
      v.destino.textContent = seg.destino || el.ultima.textContent.trim();
      v.progreso.hidden = false;
      if (seg.resultado === 'ok') {
        v.resumen.textContent = 'Instalada. La página se recargará en unos segundos.';
        avisar('');
        anotar('');
        mostrarBotones(['recargar']);
      } else if (seg.resultado === 'fallo') {
        v.resumen.textContent = 'No se ha cambiado nada: la versión anterior sigue en marcha. ' +
          'Detalle en logs/actualizacion.log del servidor.';
        avisar(seg.detalle);
        anotar('');
        v.confirmar.disabled = false;
        v.confirmar.textContent = 'Reintentar';
        mostrarBotones(['cerrar', 'comprobar', 'confirmar']);
      } else {
        v.resumen.textContent = 'Instalando en el servidor…';
        anotar('Puedes cerrar esta ventana: la actualización sigue en el servidor, y ' +
          'pinchando el estado en el desplegable de la versión se vuelve a abrir.');
        mostrarBotones(['cerrar']);
      }
      pintarProgreso();
    };

    const terminar = function (resultado, detalle) {
      if (resultado === 'ok') irAPaso(PASO_ACTUALIZACION.correcta);
      seg.duraciones[seg.paso] = Date.now() - seg.inicioPaso;
      seg.resultado = resultado;
      seg.detalle = detalle || '';
      seg.activo = false;
      clearInterval(ticker);
      clearTimeout(sondeo);
      ticker = sondeo = null;
      pintarModoProgreso();
      el.actualizar.textContent = 'Actualizar ahora';
      if (resultado === 'ok') {
        setTimeout(function () { window.location.reload(); }, 3000);
      }
    };

    // Solo cuenta lo posterior a la petición: los ficheros de fase y de estado
    // se quedan de la vez anterior.
    const posterior = function (momento) {
      if (!momento) return false;
      const t = Date.parse(momento);
      return seg.desde === null || !isFinite(t) || t >= seg.desde - MARGEN_RELOJ_MS;
    };

    const avanzar = function (d) {
      if (!seg.activo) return;
      if (Date.now() - seg.inicio > SIN_NOTICIAS_ACTUALIZACION_MS) {
        terminar('fallo', 'Sin noticias del servidor en 35 minutos.');
        return;
      }
      if (!d) {
        // El contenedor se ha parado: docker compose lo está recreando.
        seg.sinRespuesta = true;
        if (seg.paso >= PASO_ACTUALIZACION.recogida && seg.paso < PASO_ACTUALIZACION.levantando) {
          irAPaso(PASO_ACTUALIZACION.levantando);
        }
        return;
      }
      seg.sinRespuesta = false;

      if (d.instalada && d.instalada !== versionInicial) {
        terminar('ok', d.instalada);
        return;
      }
      const ultimo = d.ultimo;
      if (ultimo && posterior(ultimo.momento)) {
        if (ultimo.estado === 'ok') {
          terminar('fallo', 'La actualización terminó, pero sigue en marcha la ' +
            d.instalada + '. ' + (ultimo.detalle || ''));
          return;
        }
        if (ultimo.estado === 'fallo') {
          terminar('fallo', 'Código ' + ultimo.codigo + '. ' + (ultimo.detalle || ''));
          return;
        }
        if (ultimo.estado === 'en_marcha') irAPaso(PASO_ACTUALIZACION.comprobando);
      }
      const fase = d.fase;
      if (fase && posterior(fase.momento)) {
        if (fase.fase === 'volviendo') seg.volviendo = true;
        const paso = PASO_ACTUALIZACION[fase.fase];
        if (paso !== undefined) irAPaso(paso);
      }
      if (d.pendiente) irAPaso(PASO_ACTUALIZACION.recogida);

      if (seg.paso === PASO_ACTUALIZACION.recogida &&
          Date.now() - seg.inicioPaso > RECOGIDA_LENTA_MS) {
        avisar(d.vigilanteActivo
          ? 'El vigilante del servidor aún no ha recogido la petición.'
          : 'El vigilante del servidor no da señales: la petición se quedará sin recoger.');
      }
    };

    function sondear() {
      clearTimeout(sondeo);
      sondeo = setTimeout(function () {
        fetch(url, {credentials: 'same-origin', cache: 'no-store'})
          .then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
          })
          // Mientras se sigue una actualización, un fallo es el reinicio.
          .catch(function () { return null; })
          .then(function (d) {
            avanzar(d);
            if (seg.activo) sondear();
          });
      }, SONDEO_ACTUALIZACION_MS);
    }

    const empezar = function (desde, pasoInicial) {
      const ahora = Date.now();
      Object.assign(seg, {
        activo: true,
        desde: desde,
        inicio: ahora,
        paso: -1,
        inicioPaso: ahora,
        duraciones: [],
        resultado: null,
        detalle: '',
        sinRespuesta: false,
        volviendo: false,
        destino: el.ultima.textContent.trim(),
      });
      irAPaso(pasoInicial);
      el.actualizar.hidden = false;
      el.actualizar.textContent = 'Ver cómo va';
      el.manual.hidden = true;
      clearInterval(ticker);
      // Repinta cada medio segundo para que avancen los relojes y la barra
      // dentro del paso, aunque el servidor tarde en decir nada nuevo.
      ticker = setInterval(pintarProgreso, 500);
      // Mientras se instala mandan los pasos: los cambios quedan plegados.
      pintarNovedades(false);
      pintarModoProgreso();
      sondear();
    };

    const momentoMs = function (momento) {
      const t = Date.parse(momento || '');
      return isFinite(t) ? t : null;
    };

    // Ya en marcha al cargar la página (pedida desde otra pestaña, o la
    // página se recargó a mitad): se retoma desde lo que diga el servidor.
    const retomar = function (d) {
      if (d.enMarcha) {
        empezar(momentoMs(d.ultimo && d.ultimo.momento), PASO_ACTUALIZACION.comprobando);
      } else {
        empezar(momentoMs(d.solicitud && d.solicitud.momento), PASO_ACTUALIZACION.recogida);
      }
      avanzar(d);
    };

    const lanzar = function () {
      v.confirmar.disabled = true;
      avisar('');
      fetch(url, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {'X-CSRFToken': tokenCsrf(), 'Accept': 'application/json'},
      })
        .then(function (r) {
          // Un rechazo previo a la ruta (sesión cerrada, token no válido) llega
          // en HTML: el servidor responde, así que no es un fallo de conexión.
          return r.json().catch(function () {
            return {error: 'El servidor rechazó la petición (código ' + r.status +
              '). Recarga la página y vuelve a intentarlo.'};
          }).then(function (d) { return {ok: r.ok && !d.error, d: d}; });
        })
        .then(function (res) {
          if (res.ok) {
            empezar(momentoMs(res.d.solicitud && res.d.solicitud.momento),
              PASO_ACTUALIZACION.solicitud);
            avanzar(res.d);
            pintarModoProgreso();
            return;
          }
          // Ya pedida o en marcha (otra pestaña): se sigue esa.
          if (res.d.enMarcha || res.d.pendiente) {
            retomar(res.d);
            return;
          }
          v.confirmar.disabled = false;
          avisar(res.d.error || 'No se pudo pedir la actualización.');
        })
        .catch(function () {
          v.confirmar.disabled = false;
          avisar('No se pudo contactar con el servidor.');
        });
    };

    const mostrarVentana = function () {
      // El desplegable se quedaría abierto detrás de la ventana.
      const panel = el.actualizar.closest('.version-panel');
      if (panel) panel.hidden = true;
      const toggle = document.getElementById('version-toggle');
      if (toggle) toggle.setAttribute('aria-expanded', 'false');
      openModal('actualizacion-overlay');
    };

    const abrir = function () {
      if (seg.activo || seg.resultado) pintarModoProgreso();
      else pintarInfo();
      mostrarVentana();
    };

    const comprobar = function () {
      // Con una en marcha (o recién instalada) no hay nada que comprobar.
      if (seg.activo || seg.resultado === 'ok') {
        abrir();
        return;
      }
      // El fallo anterior ya se ha visto: se vuelve a empezar.
      seg.resultado = null;
      el.progreso.hidden = true;
      pintarComprobando();
      mostrarVentana();
      const espera = new Promise(function (resolver) {
        setTimeout(resolver, COMPROBANDO_MINIMO_MS);
      });
      Promise.all([el.consultarVersion(true), espera]).then(function () {
        // La consulta puede descubrir una actualización pedida desde otra
        // pestaña: entonces la ventana ya enseña sus pasos.
        if (!seg.activo && !seg.resultado) pintarInfo();
      });
    };

    el.actualizar.addEventListener('click', abrir);
    el.progreso.addEventListener('click', function () {
      if (el.progreso.getAttribute('role') === 'button') abrir();
    });
    el.progreso.addEventListener('keydown', function (e) {
      if ((e.key === 'Enter' || e.key === ' ') && el.progreso.getAttribute('role') === 'button') {
        e.preventDefault();
        abrir();
      }
    });
    v.confirmar.addEventListener('click', lanzar);
    v.comprobar.addEventListener('click', comprobar);
    v.cancelar.addEventListener('click', function () { closeModal('actualizacion-overlay'); });
    v.cerrar.addEventListener('click', function () { closeModal('actualizacion-overlay'); });
    v.recargar.addEventListener('click', function () { window.location.reload(); });

    const mostrarOpciones = function (d) {
      if (seg.activo) return;
      if (d.enMarcha || d.pendiente) {
        retomar(d);
        return;
      }
      el.actualizar.hidden = !d.vigilanteActivo;
      el.manual.hidden = d.vigilanteActivo;
    };

    return {
      comprobar: comprobar,
      // Tras saber si hay versión nueva (`version` es la respuesta de
      // /api/version, o null si falló): qué ofrecer y, si hay una
      // actualización en curso, seguirla.
      consultar: function (version) {
        publicada = version;
        return fetch(url, {credentials: 'same-origin', cache: 'no-store'})
          .then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
          })
          .then(function (d) {
            canal = d;
            mostrarOpciones(d);
          })
          .catch(function () {
            canal = null;
            if (seg.activo) return;
            el.actualizar.hidden = true;
            el.manual.hidden = false;
          });
      },
    };
  }

  document.addEventListener('DOMContentLoaded', function () {
    // Un flash recién renderizado se muestra solo.
    if (document.getElementById('flash-overlay')) openModal('flash-overlay');

    aplicarVista(leerVistaGuardada());

    // Delegación en el documento: los botones de las filas de la tabla se
    // pintan en bucle, y así no hace falta un listener por fila.
    document.addEventListener('click', function (e) {
      const target = e.target.closest('[data-action]');
      if (!target) return;
      const accion = target.dataset.action;

      if (accion === 'close-modal') {
        closeModal(target.dataset.modal);
      } else if (accion === 'open-modal') {
        abrirModalConCampo(target.dataset.modal);
      } else if (accion === 'preview') {
        openPreview(target.dataset.fileId, target.dataset.mime, target.dataset.name);
      } else if (accion === 'wget') {
        openWget(target.dataset);
      } else if (accion === 'copy-wget') {
        copyWget();
      } else if (accion === 'copiar-enlace') {
        copiarEnlace(target);
      } else if (accion === 'props') {
        openProps(target.dataset);
      } else if (accion === 'exif') {
        openExif(target.dataset.fileId, target.dataset.name);
      } else if (accion === 'vista') {
        cambiarVista(target.dataset.vista);
      }
    });

    // Cerrar pinchando fuera del cuadro o con Escape: antes solo se podía con
    // la X, que en el móvil queda lejos del pulgar.
    document.addEventListener('click', function (e) {
      if (e.target.classList && e.target.classList.contains('modal-overlay')) {
        closeModal(e.target.id);
      }
    });
    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape') return;
      document.querySelectorAll('.modal-overlay.open').forEach(function (o) {
        closeModal(o.id);
      });
    });

    const origenEnlace = document.getElementById('enlace-origen');
    if (origenEnlace) {
      origenEnlace.addEventListener('change', function () { mostrarOrigenEnlace(origenEnlace); });
    }

    const exifFiltro = document.getElementById('exif-filtro');
    if (exifFiltro) exifFiltro.addEventListener('input', filtrarExif);

    // El servidor guarda las fechas en UTC y no sabe en qué huso está quien
    // mira: se pasan aquí a la hora del navegador.
    document.querySelectorAll('time[data-hora-local]').forEach(function (marca) {
      const fecha = new Date(marca.dateTime);
      if (!isNaN(fecha)) marca.textContent = fecha.toLocaleString();
    });

    // Confirmaciones de formulario (borrar, resetear contraseña…).
    document.querySelectorAll('form[data-confirm]').forEach(function (form) {
      form.addEventListener('submit', function (e) {
        if (!window.confirm(form.dataset.confirm)) e.preventDefault();
      });
    });

    // Eliminar una carpeta: el botón se activa al escribir su nombre. El
    // servidor lo vuelve a comprobar con las mismas reglas.
    document.querySelectorAll('form[data-confirmar-nombre]').forEach(function (form) {
      const campo = form.querySelector('input[name="confirmacion"]');
      const boton = form.querySelector('button[type="submit"]');
      const comprobar = function () {
        const escrito = campo.value.normalize('NFC').trim().replace(/\s+/g, ' ');
        boton.disabled = escrito !== form.dataset.confirmarNombre;
      };
      campo.addEventListener('input', comprobar);
      comprobar();
    });

    // Formularios que no deben enviarse dos veces: el segundo envío cancela la
    // respuesta del primero.
    document.querySelectorAll('form[data-enviando]').forEach(function (form) {
      const boton = form.querySelector('button[type="submit"]');
      const textoOriginal = boton.textContent;
      form.addEventListener('submit', function () {
        boton.disabled = true;
        boton.textContent = form.dataset.enviando;
      });
      // Al volver con "atrás" el navegador puede restaurar el botón bloqueado.
      window.addEventListener('pageshow', function () {
        boton.disabled = false;
        boton.textContent = textoOriginal;
      });
    });

    // Radios de visibilidad.
    document.querySelectorAll('input[name="visibility"]').forEach(function (radio) {
      radio.addEventListener('change', sincronizarListaUsuarios);
    });
    sincronizarListaUsuarios();

    // Nombres de los ficheros elegidos.
    const fileInput = document.getElementById('file-input');
    if (fileInput) prepararSelectorArchivos(fileInput);

    // Interruptores de Ajustes: el texto de al lado se pinta en el servidor,
    // así que sin esto seguiría diciendo "Desactivado" con el interruptor ya
    // movido, hasta guardar.
    document.querySelectorAll('.switch input[type="checkbox"]').forEach(function (casilla) {
      casilla.addEventListener('change', function () {
        const texto = casilla.parentElement.querySelector('.switch-texto');
        if (texto) texto.textContent = casilla.checked ? 'Activado' : 'Desactivado';
      });
    });

    // Desplegable de versión (solo admins): consulta la última publicada.
    const vToggle = document.getElementById('version-toggle');
    if (vToggle) {
      const panel = document.getElementById('version-panel');
      const ultima = document.getElementById('version-ultima');
      const estado = document.getElementById('version-estado');
      const aviso = document.getElementById('version-aviso');
      const comprobar = document.getElementById('version-comprobar');
      const actualizacion = crearPanelActualizacion(vToggle.dataset.urlActualizacion, {
        instalada: document.getElementById('version-instalada'),
        ultima: ultima,
        actualizar: document.getElementById('version-actualizar'),
        manual: document.getElementById('version-manual'),
        progreso: document.getElementById('version-progreso'),
        consultarVersion: function (forzar) { return consultar(forzar); },
      });

      const consultarPublicada = function (forzar) {
        ultima.textContent = '…';
        estado.hidden = true;
        aviso.hidden = true;
        return fetch(vToggle.dataset.url + (forzar ? '?forzar=1' : ''), {credentials: 'same-origin'})
          .then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
          })
          .then(function (d) {
            vToggle.classList.toggle('hay-nueva', d.al_dia === false);
            vToggle.title = d.al_dia === false ? 'Hay una versión nueva: la ' + d.ultima : '';
            if (!d.ultima) { ultima.textContent = 'no disponible'; return d; }
            ultima.textContent = d.ultima;
            estado.hidden = false;
            estado.className = 'version-estado ' + (d.al_dia ? 'version-estado-ok' : 'version-estado-nueva');
            estado.textContent = d.al_dia ? 'Al día' : 'Nueva';
            aviso.hidden = d.al_dia;
            return d;
          })
          .catch(function () {
            ultima.textContent = 'no disponible';
            return null;
          });
      };

      const consultar = function (forzar) {
        return consultarPublicada(forzar)
          // Siempre, haya versión nueva o no: si hay una actualización en
          // curso (pedida desde otra pestaña, por ejemplo) se sigue igual.
          .then(actualizacion.consultar);
      };

      // Al cargar solo se mira si hay versión nueva, para el punto de la barra.
      // Seguir una actualización recarga la página al acabar, y eso no puede
      // pasarle a quien no ha abierto el desplegable.
      consultarPublicada(false);

      const cerrar = function () {
        panel.hidden = true;
        vToggle.setAttribute('aria-expanded', 'false');
      };
      vToggle.addEventListener('click', function () {
        const abrir = panel.hidden;
        panel.hidden = !abrir;
        vToggle.setAttribute('aria-expanded', abrir ? 'true' : 'false');
        if (abrir) consultar(false);
      });
      comprobar.addEventListener('click', actualizacion.comprobar);
      document.addEventListener('click', function (e) {
        if (!panel.hidden && !e.target.closest('.version-menu')) cerrar();
      });
      document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') cerrar();
      });
    }

    const filtros = document.getElementById('file-filters');
    if (filtros) iniciarFiltros(filtros);

    const lote = document.getElementById('lote-form');
    if (lote) iniciarLote(lote);

    const uploadForm = document.getElementById('upload-form');
    if (uploadForm) prepararSubidaPorTrozos(uploadForm);

    const envioForm = document.getElementById('enlace-subida-form');
    if (envioForm) prepararSubida(envioForm);

    const comprobacion = document.getElementById('comprobacion-aparato');
    if (comprobacion) comprobarAparato(comprobacion);

    const reloj = document.getElementById('reloj');
    if (reloj) iniciarReloj(reloj);

    const barraRed = document.getElementById('netbar');
    if (barraRed) iniciarBarraRed(barraRed);

    iniciarTooltips();
  });
})();

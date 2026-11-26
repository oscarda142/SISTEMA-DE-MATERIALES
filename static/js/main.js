// JavaScript personalizado para el Sistema de Suministros

// Confirmar acciones importantes
function confirmarAccion(mensaje) {
	return confirm(mensaje || '¿Está seguro de realizar esta acción?');
}

// Formatear números con separadores de miles
function formatearNumero(numero) {
	return numero.toString().replace(/\B(?=(\d{3})+(?!\d))/g, ',');
}

// Validar formulario antes de enviar
function validarFormulario(formId) {
	const form = document.getElementById(formId);
	if (!form.checkValidity()) {
		form.classList.add('was-validated');
		return false;
	}
	return true;
}

// Mostrar/ocultar loading
function mostrarLoading() {
	document.body.style.cursor = 'wait';
}

function ocultarLoading() {
	document.body.style.cursor = 'default';
}

// Tooltips de Bootstrap
document.addEventListener('DOMContentLoaded', function () {
	var tooltipTriggerList = [].slice.call(
		document.querySelectorAll('[data-bs-toggle="tooltip"]')
	);
	var tooltipList = tooltipTriggerList.map(function (tooltipTriggerEl) {
		return new bootstrap.Tooltip(tooltipTriggerEl);
	});
});

"""Canonical legal drafts. Content is data so presentation can evolve independently."""

LEGAL_VERSION = "2026-10-25-draft.1"

DOCUMENTS = {
    "privacy": {
        "title": "Política de Privacidad",
        "summary": "Borrador informativo sobre el tratamiento de datos personales en Atiende y Vende (AYY).",
        "sections": [
            {"title": "1. Estado e identificación del operador", "paragraphs": [
                "Este documento es un borrador sujeto a revisión jurídica. Atiende y Vende (AYY) es la marca comercial mostrada por la plataforma; la marca no sustituye la identificación legal obligatoria del responsable.",
                "La razón social o nombre legal, RUC cuando corresponda, domicilio legal o comercial y canales de privacidad y soporte se muestran desde la configuración pública. Si figuran como pendientes, el documento no debe considerarse definitivo ni aprobado legalmente."
            ]},
            {"title": "2. Alcance y roles", "paragraphs": [
                "AYY trata los datos de las cuentas que contratan o administran el servicio para gestionar acceso, seguridad, soporte y operación del SaaS. En esos flujos, el rol jurídico concreto del operador debe confirmarse durante la revisión legal.",
                "Cuando una empresa cliente usa AYY para atender a sus propios clientes, esa empresa normalmente determina las finalidades y medios esenciales del tratamiento y AYY puede actuar como encargado respecto de los datos procesados por cuenta de ella. La asignación exacta depende de cada flujo, contrato e integración y no se afirma de forma universal."
            ]},
            {"title": "3. Datos tratados según las funciones implementadas", "paragraphs": [
                "La plataforma puede tratar datos de cuentas y roles; información de empresas; conversaciones de WhatsApp y del widget web; nombres, teléfonos, correos y datos comerciales de leads; pedidos, entrega y comprobantes de pago; fotografías y otros archivos enviados en conversaciones; imágenes, marcas y promociones cargadas para Marketing; y registros técnicos de sesión, actividad y uso de modelos.",
                "También se almacenan credenciales cifradas o tokens de proveedores configurados por usuarios autorizados, como WhatsApp Cloud, proveedores de IA y Google Calendar. Estos secretos no se muestran al público ni se envían deliberadamente al navegador. Facebook, Instagram y TikTok aparecen como integraciones futuras o pendientes de configuración; no se afirma que estén operativas o aprobadas por Meta."
            ]},
            {"title": "4. Finalidades y bases", "paragraphs": [
                "Los datos se usan para crear y proteger cuentas, prestar las funciones solicitadas, enrutar conversaciones, gestionar pedidos y oportunidades, ejecutar automatizaciones configuradas, generar contenido solicitado, atender soporte y mantener la seguridad. La base jurídica aplicable —consentimiento, ejecución contractual, obligación legal u otra permitida— debe evaluarse para cada tratamiento y relación.",
                "Las empresas clientes son responsables de informar a sus contactos y obtener las autorizaciones que correspondan para sus campañas, conversaciones, publicaciones, fotografías y bases de datos."
            ]},
            {"title": "5. Inteligencia artificial", "paragraphs": [
                "Los agentes pueden enviar instrucciones, contexto y partes de una conversación al proveedor de IA configurado para generar respuestas, transcripciones o análisis. Las respuestas pueden ser inexactas y requieren supervisión humana, especialmente para decisiones relevantes, precios, promociones, pedidos y atención de reclamos.",
                "AYY no presenta la IA como sustituto de asesoría profesional ni garantiza resultados comerciales."
            ]},
            {"title": "6. Proveedores y transferencias", "paragraphs": [
                "La implementación admite proveedores configurables de IA, WhatsApp/Meta para mensajería cuando el canal está conectado, correo para verificaciones, Google Calendar cuando se autoriza y la infraestructura técnica de alojamiento y base de datos elegida por el operador. La lista contractual, ubicación y transferencias internacionales deben completarse y verificarse antes de publicar esta política."
            ]},
            {"title": "7. Seguridad", "paragraphs": [
                "Se verificó en el código el uso de cookies de sesión HTTP-only, controles de roles, filtros por empresa o cliente en módulos sensibles y cifrado de varias credenciales externas. Ninguna medida elimina todos los riesgos; no se declaran certificaciones, auditorías ni garantías que no hayan sido acreditadas."
            ]},
            {"title": "8. Conservación", "paragraphs": [
                "No se encontró una política automática y uniforme de conservación o borrado para todas las categorías. Los datos permanecen mientras existan en las tablas o archivos de la plataforma, hasta que se eliminen por una función autorizada, una solicitud procedente o una política futura. Los plazos legales y operativos concretos quedan pendientes de definición y revisión."
            ]},
            {"title": "9. Derechos de las personas", "paragraphs": [
                "Las personas pueden solicitar información, acceso, actualización o rectificación, cancelación o eliminación cuando proceda, oposición y revocación del consentimiento, conforme a la Ley peruana N.º 29733 y su Reglamento aprobado por D.S. N.º 016-2024-JUS. Antes de actuar, se verificará la identidad y la relación con la empresa correspondiente.",
                "Las solicitudes deben dirigirse al correo de privacidad publicado o seguir la página de Eliminación de Datos. Si el contacto aparece pendiente, el operador debe completarlo antes de publicar el documento."
            ]},
            {"title": "10. Cambios", "paragraphs": [
                "Cada edición se identifica con una versión, estado, fecha de actualización y, cuando se publica, fecha de vigencia. Las versiones aceptadas se conservan asociadas al registro de aceptación y no se atribuyen retroactivamente."
            ]},
        ],
    },
    "terms": {
        "title": "Términos y Condiciones",
        "summary": "Borrador de condiciones de uso del servicio SaaS Atiende y Vende (AYY).",
        "sections": [
            {"title": "1. Operador y alcance", "paragraphs": ["Estos términos regulan el acceso al SaaS Atiende y Vende (AYY). La identificación legal del operador y sus canales oficiales deben completarse antes de publicar una versión definitiva.", "AYY ofrece herramientas para atención comercial, agentes de IA, conversaciones, leads, pedidos, personal, marketing, fotografías y promociones. La disponibilidad concreta depende de la configuración, rol y plan real de cada cuenta."]},
            {"title": "2. Cuentas, roles y seguridad", "paragraphs": ["La persona usuaria debe proporcionar datos veraces, proteger sus credenciales y usar únicamente los permisos asignados. Las empresas administran a su personal y responden por mantener los accesos actualizados.", "No se permite intentar acceder a otra empresa, eludir controles, extraer secretos, alterar el servicio o usar cuentas ajenas."]},
            {"title": "3. Responsabilidades de las empresas", "paragraphs": ["Cada empresa es responsable de la licitud y exactitud de los datos, catálogos, precios, disponibilidad, condiciones de entrega, promociones y comunicaciones que configure; también de informar a sus clientes y atender sus obligaciones de consumo, tributarias y de protección de datos."]},
            {"title": "4. IA y supervisión humana", "paragraphs": ["Las respuestas generadas por IA pueden contener errores. La empresa debe revisar instrucciones, conocimiento y acciones habilitadas, mantener mecanismos de atención humana y verificar información relevante antes de usarla o comunicarla.", "AYY no garantiza ventas, conversiones ni resultados específicos."]},
            {"title": "5. WhatsApp y servicios de terceros", "paragraphs": ["Las conexiones con WhatsApp, proveedores de IA, correo, calendarios u otros servicios se rigen además por sus propias condiciones. Cambios, límites o interrupciones de terceros pueden afectar funciones de AYY.", "Facebook, Instagram y TikTok no se consideran conectados por aparecer en la interfaz; cualquier integración futura requerirá configuración y autorización válidas."]},
            {"title": "6. Fotografías, marcas y publicaciones", "paragraphs": ["Quien carga fotografías, logotipos, textos o marcas declara contar con los derechos y permisos necesarios. La programación o publicación de contenido en redes requiere una autorización expresa y una conexión real; AYY no debe publicar automáticamente solo por crear un borrador."]},
            {"title": "7. Contenido prohibido", "paragraphs": ["Se prohíbe usar el servicio para fraude, suplantación, acoso, discriminación ilícita, malware, violación de derechos, spam o actividades contrarias a la ley o a las reglas de los canales conectados."]},
            {"title": "8. Suspensión y cancelación", "paragraphs": ["El acceso puede limitarse ante riesgos de seguridad, incumplimiento grave, uso ilícito o requerimiento válido. Antes de aplicar medidas permanentes deben evaluarse el caso, las obligaciones legales y, cuando corresponda, una vía de subsanación. Los efectos de cancelación y exportación de datos quedan pendientes de definición contractual."]},
            {"title": "9. Planes, pagos y disponibilidad", "paragraphs": ["Solo aplican los planes, periodos, precios y promociones que la interfaz o una propuesta vigente muestre de forma verificable. Este documento no crea precios, renovaciones, penalidades ni devoluciones no implementadas o pactadas.", "El servicio puede sufrir mantenimiento o fallas. No se promete disponibilidad absoluta ni se excluyen derechos que la ley reconozca a consumidores o usuarios."]},
            {"title": "10. Reclamos, cambios y ley aplicable", "paragraphs": ["Las consultas y reclamos se reciben por el canal de soporte publicado. El procedimiento formal, libro de reclamaciones y jurisdicción competente deben ser confirmados por el operador y su asesoría jurídica.", "La legislación peruana se considera para este borrador, sin limitar normas imperativas que resulten aplicables. Los cambios se versionarán y las nuevas aceptaciones se solicitarán cuando corresponda."]},
        ],
    },
    "data_deletion": {
        "title": "Eliminación de Datos",
        "summary": "Canal informativo para ejercer derechos y solicitar desconexiones; no ejecuta borrados automáticos.",
        "sections": [
            {"title": "1. Solicitudes disponibles", "paragraphs": ["Puedes solicitar acceso, actualización o rectificación, cancelación o eliminación cuando proceda, oposición, revocación de una autorización o desconexión de una cuenta social.", "Esta página no borra datos al ingresar un correo ni simula un callback de Meta. La recepción automatizada con código de seguimiento está pendiente hasta contar con infraestructura segura."]},
            {"title": "2. Cómo solicitarlo", "paragraphs": ["Escribe al correo de privacidad publicado e indica: nombre, correo o teléfono relacionado, empresa con la que interactuaste, derecho que deseas ejercer y una descripción suficiente para ubicar los datos. No envíes contraseñas, tokens ni documentos de identidad completos en el primer mensaje."]},
            {"title": "3. Verificación y evaluación", "paragraphs": ["Antes de revelar, modificar o borrar información se verificará la identidad y la relación con la empresa correspondiente. El personal autorizado revisará el alcance, posibles obligaciones de conservación y los sistemas afectados. Nunca se eliminarán datos de otra empresa ni se ejecutará un borrado irreversible solo por conocer un correo."]},
            {"title": "4. Redes sociales", "paragraphs": ["Si en el futuro autorizas Facebook, Instagram o TikTok, podrás pedir la revocación o desconexión. Actualmente la presencia de estas redes en la interfaz no implica OAuth activo, aprobación de Meta ni publicación automática."]},
            {"title": "5. Resultado", "paragraphs": ["El canal de privacidad comunicará el resultado o solicitará información adicional. Los plazos y excepciones aplicables deben determinarse conforme a la normativa y al rol de AYY o de la empresa cliente en cada caso."]},
        ],
    },
    "cookies": {
        "title": "Política de Cookies",
        "summary": "Inventario basado en las tecnologías encontradas actualmente en la aplicación.",
        "sections": [
            {"title": "1. Tecnologías necesarias", "paragraphs": ["AYY usa una cookie HTTP-only de sesión llamada access_token para mantener el acceso autenticado. Su duración configurada actualmente es de hasta 7 días y puede variar por despliegue. Los flujos de portal o verificación pueden usar cookies técnicas equivalentes.", "Estas cookies son necesarias para autenticación y seguridad; no se usan aquí como prueba de consentimiento de marketing."]},
            {"title": "2. Preferencia de idioma", "paragraphs": ["La preferencia de idioma se guarda en la cookie openlivery.lang y en localStorage con una duración configurada de 1 año para la cookie. Se usa únicamente para recordar si la interfaz se muestra en español o inglés."]},
            {"title": "3. Almacenamiento local funcional", "paragraphs": ["El widget puede guardar un identificador aleatorio de sesión en localStorage para conservar la continuidad de una conversación. La recuperación de contraseña usa sessionStorage temporal para mantener el paso del flujo en esa pestaña."]},
            {"title": "4. Analítica y marketing", "paragraphs": ["No se encontraron en el frontend actual cookies de analítica, píxeles publicitarios ni rastreadores de marketing activos. Por ello no se muestra un banner de consentimiento opcional. Si se incorporan estas tecnologías, deberán documentarse y bloquearse hasta obtener el consentimiento que corresponda."]},
            {"title": "5. Control", "paragraphs": ["Puedes borrar cookies y almacenamiento desde tu navegador. Bloquear tecnologías necesarias puede impedir iniciar sesión o mantener una conversación. Esta política se actualizará si cambia la implementación."]},
        ],
    },
}

<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Conectar un agente de IA a Vilna (Vilna Agent Access)

[English](connect.md) · [Українська](connect.uk.md) · **Español**

Vilna Agent Access permite que un agente de IA que ya usas (Claude Desktop, Cursor, Goose, Codex u otro cliente MCP) lea partes de este ordenador a través de Sandro, la capa de permisos de Vilna. El agente inicia un pequeño programa, `vilna-agent-bridge`, como servidor MCP local; el puente pregunta a Sandro, y decide Sandro. El diseño está en el [ADR 0038](../adr/0038-agent-access.md); el protocolo, en [protocol.md](../../sandro/docs/protocol.md).

Lo que trae la primera versión, y nada más:

- **Solo el perfil Observador:** leer archivos en las carpetas que permitiste, el hardware, los ajustes, el calendario, el tiempo y la lista de programas instalados. Sin cambios, sin correo, sin contraseñas.
- **Consentimiento solo en la ventana de Sandro**, nunca en el chat o el diálogo del propio agente.
- **Desactivado por defecto.** Nada llega a Sandro hasta que lo activas.

## 1. Antes de empezar

Necesitas la ruta de `vilna-agent-bridge`. El programa está en el paquete del mismo nombre. Comprueba que está instalado:

```sh
command -v vilna-agent-bridge
```

Si no muestra nada, instala el paquete y reinicia el ordenador:

```sh
sudo transactional-update pkg install vilna-agent-bridge
```

Abajo, `/path/to/vilna-agent-bridge` representa esa ruta. La configuración no lleva token, clave ni contraseña: es Sandro, no el agente, quien averigua qué programa pregunta.

## 2. Activa el acceso de agentes en Sandro

El acceso de agentes tiene un interruptor principal que guarda Sandro. Activarlo te pregunta en la propia ventana de Sandro; desactivarlo funciona al instante. El interruptor pertenece a la sección «Agentes» de la ventana Permisos de Sandro, que todavía se está construyendo; hasta que esté, solo se llega a él por el protocolo de Sandro (`sandro.agents.enable`). Mientras está desactivado, todo agente recibe la respuesta «el acceso de agentes está desactivado».

## 3. Añade la configuración a tu agente

Imprime el fragmento para tu cliente y ponlo donde indica la herramienta (en su segunda salida, stderr):

```sh
python3 tools/agent_client_config.py claude-desktop --bridge /path/to/vilna-agent-bridge
python3 tools/agent_client_config.py cursor --bridge /path/to/vilna-agent-bridge
python3 tools/agent_client_config.py goose --bridge /path/to/vilna-agent-bridge
python3 tools/agent_client_config.py codex --bridge /path/to/vilna-agent-bridge
python3 tools/agent_client_config.py universal --bridge /path/to/vilna-agent-bridge
```

Los formatos vienen de la documentación pública de cada cliente; la herramienta muestra el enlace y la fecha en que se leyó. Que los clientes ejecuten de verdad el puente en Vilna aún no está confirmado. Reinicia el agente después de cambiar su configuración.

## 4. Emparejamiento

La primera vez que un agente se conecta, Sandro muestra su propia ventana: el programa pide acceso al sistema, el perfil es Observador y Sandro pregunta si el programa trabaja con un modelo en la nube. El nombre de la ventana lo averigua Sandro, no lo dice el agente. Si no lo sabes, deja el valor por defecto, «en la nube». Si dices que no o no respondes, el agente no recibe nada.

## 5. Qué verás en la ventana de permiso

Cuando el agente quiere leer algo, Sandro pregunta en su ventana. La pregunta empieza con el nombre del agente tal como lo conoce Sandro y muestra el motivo del agente como palabras del propio agente. Respondes allí: denegar, una vez o un permiso más largo para leer cuando Sandro lo ofrece. Los cambios, enviar correo, las contraseñas, los ajustes del propio Sandro, el registro, la reversión del sistema, hacer clic en otras ventanas y la VPN nunca se ofrecen a agentes externos.

## 6. Comprobación desde un terminal

```sh
python3 tools/agent_client_config.py check --bridge /path/to/vilna-agent-bridge
```

Imprime dos órdenes: la primera muestra la versión del puente, la segunda le pide la lista de herramientas. Sandro ve la segunda como un programa nuevo (tu terminal) y pregunta por el emparejamiento: **responde No**. Tu terminal no es un agente, y emparejarlo dejaría entrar todo lo que se inicie desde un terminal igual. «El acceso de agentes está desactivado» o «no emparejado» también demuestran que el puente llega a Sandro.

## 7. Desactivar

Desactivar el interruptor principal, o revocar un agente, surte efecto en el siguiente mensaje del agente. Sandro lleva un registro de lo que cada agente pidió y recibió.

## Lo que Vilna no promete

Sandro muestra al agente solo lo que permitiste y lleva un registro. Lo que el agente haga después con esos datos depende del agente y de su dueño; para los agentes en la nube, el enmascaramiento de datos personales llega después de la alfa. No «tus datos están a salvo».

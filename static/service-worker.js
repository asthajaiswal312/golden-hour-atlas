self.addEventListener("push", event => {
  let message = {};
  if (event.data) {
    try {
      message = event.data.json();
    } catch {
      message.body = event.data.text();
    }
  }
  event.waitUntil(self.registration.showNotification(
    message.title || "Golden Hour Atlas",
    {
      body: message.body || "A dashboard update is available.",
      tag: message.tag || "golden-hour-atlas",
      data: {url: message.url || "/"}
    }
  ));
});

self.addEventListener("notificationclick", event => {
  event.notification.close();
  event.waitUntil(clients.openWindow(event.notification.data.url || "/"));
});

// ❌ before — validating shape, not origin
async function handleWebhook_unsafe(req, res) {
  const event = req.body;
  if (event.type === 'payment_intent.succeeded')
    await releaseEscrow(event.data.object);
  res.sendStatus(200);
}

// ✅ after — verify signature before touching anything
async function handleWebhook(req, res) {
  let event;
  try {
    event = stripe.webhooks.constructEvent(
      req.rawBody,
      req.headers['stripe-signature'],
      WEBHOOK_SECRET
    );
  } catch (err) {
    return res.sendStatus(400);
  }
  if (event.type === 'payment_intent.succeeded')
    await releaseEscrow(event.data.object);
  res.sendStatus(200);
}

# GD Enhance Consultant Team outreach plan

Start with people who previously asked about the service and gave permission for the channel you select. Run the email and text sequences for separate groups in the first pilot. If a contact agreed to both, pick the channel they prefer.

## Execution actions

1. **Define one offer.** Choose the audience, outcome, and small first step. Example for GD Enhance prospects is a 15-minute review of how their business follows up with inbound leads.
2. **Prepare the offer facts.** Add one practical tip, confirmed timing, what the customer needs to provide, and any approved proof. Use proof you can substantiate and have permission to share.
3. **Create two lists.** Use **Customer lists** to import one for email and one for text. Review the opt-in totals. Use the **Email finder** to research public business inboxes for your review list.
4. **Open appointment availability.** Add times before sending. The bot can offer a booking link once the customer asks to book and a slot is available.
5. **Draft and review.** Choose a list and channel in **Campaign planner**, draft the sequence, edit it, and check **Preview send times**. Send a live test to your own inbox and number after provider setup.
6. **Queue the campaign.** Review replies daily and have the team handle quotes, pricing, complaints, cancellation, and replies the AI cannot resolve. Compare reply and appointment rates across the two lists before increasing volume.

## Sample calendar

The dates below are an example. Pick the dates in the app after the live test. All times are Central.

| Channel | Initial send | First follow-up | Second follow-up |
| --- | --- | --- | --- |
| Email | Tue, Dec 1, 2026 at 10 a.m. | Fri, Dec 4 at 10 a.m. | Tue, Dec 8 at 10 a.m. |
| Text | Wed, Dec 2, 2026 at 11 a.m. | Mon, Dec 7 at 9 a.m. | — |

Email defaults to follow-ups after 72 and 168 hours. Text defaults to one follow-up after 72 hours. In live mode, automated campaign outreach runs weekdays from 9 a.m. to 5 p.m. in the configured time zone. Weekend and after-hours messages move to the next window. Actual follow-up times depend on when the initial message was accepted. A reply stops queued follow-ups on that channel. An opt-out also blocks later campaign sends on that channel.

## Example outreach

### Email

**Initial.** Subject: A first step to booking more appointments.

Hi {first_name}, are you still looking to book more appointments from leads you already have? I can offer a 15-minute review of how your team follows up. Bring one recent inquiry and we’ll use it to look for a step you can improve. Would you like the details?

**First follow-up.** Here’s one thing to try today. Check the time between your last five inquiries and the first response that actually answered the customer’s question. Want help deciding what to change first?

**Second follow-up.** If booking more of your existing leads is still a priority, we can review one recent inquiry together. Would that help?

### Text

**Initial.** Hi {first_name}, still looking to book more appointments from the leads you already have? I can offer a 15-minute follow-up review. Want the details?

**Follow-up.** Quick tip: check how long your last five inquiries waited for a useful first reply. Want help working through one of them?

The system appends the business identity and channel opt-out instructions.

## How the AI responds

| Customer reply | What happens |
| --- | --- |
| “Yes, tell me more” | Explain the approved first step and ask one question. |
| “Can you send proof?” | Share the approved example, or send the conversation to the team if proof is missing. |
| “How fast could I get started?” | Share the confirmed turnaround if it is on file. Otherwise route to the team. |
| “What do you need from me?” | Explain the approved first step or what to bring. |
| “Can I book a time?” | Send the booking link if a slot is open. |
| “How much does it cost?” | Route to the team. |
| “No thanks” or a simple acknowledgment | End the follow-up sequence. |
| “STOP” or “Please remove me” | Suppress the channel and cancel pending outreach. |

Campaign tracking includes provider-accepted messages, customer replies, booked appointments, approximate email opens when enabled, and confirmed payment sessions when Stripe is connected.

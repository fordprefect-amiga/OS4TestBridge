# Maintenance `ack_sequence` contract (7AJ)

- Scope: monotonic per `(maintenance_request_id, maintenance_nonce, guest_instance_id)` session.
- First accepted pause acknowledgement requires `ack_sequence >= 1`.
- Revalidation of an unchanged acknowledgement is allowed when both `ack_sequence` and `ack_epoch` are unchanged.
- A changed acknowledgement for the same session must not decrease `ack_sequence`.
- A same-sequence acknowledgement with a changed epoch is invalid.
- A higher-sequence acknowledgement with a lower epoch is invalid.
- `guest_instance_id` must remain stable within a host session.
- Numeric fields are unsigned decimal and are rejected when malformed or outside uint64 range.

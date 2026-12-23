package ru.mobileup.emulator;

import java.util.UUID;

record Snapshot(UUID operationId, String recipient, String type, int version, String status,
                Certificate certificate, String rejection) {
    record Certificate(String number, String issuedAt) {}

    static Snapshot accepted(UUID id, String recipient, String type) {
        return new Snapshot(id, recipient, type, 1, "ACCEPTED", null, null);
    }
}

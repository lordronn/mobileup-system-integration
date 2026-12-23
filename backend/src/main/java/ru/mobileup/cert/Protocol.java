package ru.mobileup.cert;

import tools.jackson.databind.JsonNode;

import java.util.UUID;

import static ru.mobileup.cert.Input.*;
import static ru.mobileup.cert.Model.*;

final class Protocol {
    static Snapshot snapshot(JsonNode value) {
        fields(value, "operationId", "recipient", "type", "version", "status", "certificate", "rejection");
        UUID operation = id(string(value, "operationId"));
        Status status;
        try {
            status = Status.valueOf(string(value, "status"));
        } catch (IllegalArgumentException ex) {
            throw ApiError.invalid();
        }
        int version = status == Status.ACCEPTED ? 1 : 2;
        if (status == Status.QUEUED || integer(value, "version") != version) throw ApiError.invalid();
        Certificate certificate = null;
        String rejection = null;
        if (value.hasNonNull("certificate")) {
            JsonNode cert = fields(value.get("certificate"), "number", "issuedAt");
            certificate = new Certificate(exact(cert, "number", 256), time(string(cert, "issuedAt")));
        }
        if (value.hasNonNull("rejection")) rejection = exact(value, "rejection", 1000);
        if ((status == Status.ISSUED) != (certificate != null)
                || (status == Status.REJECTED) != (rejection != null)) throw ApiError.invalid();
        return new Snapshot(operation, exact(value, "recipient", 120), exact(value, "type", 64),
                version, status, certificate, rejection);
    }

    private static String exact(JsonNode node, String key, int max) {
        String raw = string(node, key);
        if (!raw.equals(text(raw, max))) throw ApiError.invalid();
        return raw;
    }

    static UUID identify(JsonNode value, String key) {
        try {
            return value == null ? null : id(string(value, key));
        } catch (ApiError error) {
            return null;
        }
    }
}

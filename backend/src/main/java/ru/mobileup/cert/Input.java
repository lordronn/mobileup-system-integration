package ru.mobileup.cert;

import jakarta.servlet.http.HttpServletRequest;
import tools.jackson.core.JacksonException;
import tools.jackson.core.StreamReadFeature;
import tools.jackson.databind.DeserializationFeature;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import java.io.IOException;
import java.time.DateTimeException;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.Set;
import java.util.UUID;

import static ru.mobileup.cert.ApiError.invalid;

final class Input {
    static final int MAX_BODY = 65536;
    static final JsonMapper JSON = JsonMapper.builder()
            .enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS).build();

    static byte[] bytes(HttpServletRequest req) {
        try {
            byte[] body = req.getInputStream().readNBytes(MAX_BODY + 1);
            if (body.length > MAX_BODY) throw invalid();
            return body;
        } catch (IOException ex) {
            throw invalid();
        }
    }

    static JsonNode parse(byte[] body) {
        try {
            JsonNode node = JSON.readTree(body);
            if (node == null || !node.isObject()) throw invalid();
            return node;
        } catch (JacksonException ex) {
            throw invalid();
        }
    }

    static JsonNode body(HttpServletRequest req, String... fields) {
        return fields(parse(bytes(req)), fields);
    }

    static JsonNode fields(JsonNode node, String... fields) {
        if (node == null || !node.isObject() || !Set.of(fields).containsAll(node.propertyNames())) throw invalid();
        return node;
    }

    static String string(JsonNode node, String key) {
        JsonNode value = node.get(key);
        if (value == null || !value.isString()) throw invalid();
        return value.stringValue();
    }

    static String text(String raw, int max) {
        if (raw.codePoints().anyMatch(c -> Character.isISOControl(c) || Character.getType(c) == Character.SURROGATE))
            throw invalid();
        int first = 0, end = raw.length();
        while (first < end && Character.isSpaceChar(raw.charAt(first))) first++;
        while (end > first && Character.isSpaceChar(raw.charAt(end - 1))) end--;
        String value = raw.substring(first, end);
        if (value.isEmpty() || value.codePointCount(0, value.length()) > max) throw invalid();
        return value;
    }

    static long integer(JsonNode node, String key) {
        JsonNode value = node.get(key);
        if (value == null || !value.isIntegralNumber() || !value.canConvertToLong()) throw invalid();
        return value.longValue();
    }

    static UUID id(String value) {
        try {
            UUID parsed = UUID.fromString(value);
            if (!parsed.toString().equalsIgnoreCase(value)) throw invalid();
            return parsed;
        } catch (IllegalArgumentException ex) {
            throw invalid();
        }
    }

    static Instant time(String value) {
        try {
            OffsetDateTime parsed = OffsetDateTime.parse(value);
            if (parsed.getYear() < 1 || parsed.getYear() > 9999) throw invalid();
            int utcYear = parsed.withOffsetSameInstant(ZoneOffset.UTC).getYear();
            if (utcYear < 1 || utcYear > 9999) throw invalid();
            return parsed.toInstant();
        } catch (DateTimeException ex) {
            throw invalid();
        }
    }
}

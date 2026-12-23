package ru.mobileup.emulator;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.InvalidMediaTypeException;
import org.springframework.http.MediaType;
import tools.jackson.core.JacksonException;
import tools.jackson.core.StreamReadFeature;
import tools.jackson.databind.DeserializationFeature;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

final class RequestValidation {
    private static final int MAX_BODY = 65536;
    private static final Pattern UUID_PATTERN = Pattern.compile(
            "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}");
    private static final JsonMapper MAPPER = JsonMapper.builder()
            .enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .build();

    private RequestValidation() {}

    static JsonNode body(HttpServletRequest request, Set<String> keys) {
        try {
            String contentType = request.getContentType();
            if (contentType == null
                    || !MediaType.APPLICATION_JSON.isCompatibleWith(MediaType.parseMediaType(contentType))) {
                throw ApiException.validation();
            }
            if (request.getContentLengthLong() > MAX_BODY) {
                throw new ApiException(400, "BODY_TOO_LARGE", "Размер запроса превышает 64 КиБ");
            }
            byte[] body = request.getInputStream().readNBytes(MAX_BODY + 1);
            if (body.length > MAX_BODY) {
                throw new ApiException(400, "BODY_TOO_LARGE", "Размер запроса превышает 64 КиБ");
            }
            String utf8 = StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(body)).toString();
            JsonNode node = MAPPER.readTree(utf8);
            if (node == null || !node.isObject() || !node.propertyNames().equals(keys)) {
                throw ApiException.validation();
            }
            return node;
        } catch (IOException | JacksonException | InvalidMediaTypeException ex) {
            throw ApiException.validation();
        }
    }

    static UUID uuid(String text) {
        if (text == null || !UUID_PATTERN.matcher(text).matches()) {
            throw ApiException.validation();
        }
        return UUID.fromString(text);
    }

    static String text(JsonNode node, String key, int maxLength) {
        JsonNode field = node.get(key);
        if (field == null || !field.isTextual()) {
            throw ApiException.validation();
        }
        String value = field.stringValue();
        // Keep validation at Unicode code-point boundaries, matching the API contract.
        if (value.codePoints().anyMatch(cp -> Character.isISOControl(cp)
                || cp >= Character.MIN_SURROGATE && cp <= Character.MAX_SURROGATE)) {
            throw ApiException.validation();
        }
        int start = 0;
        int end = value.length();
        while (start < end && space(value.codePointAt(start))) {
            start += Character.charCount(value.codePointAt(start));
        }
        while (end > start && space(value.codePointBefore(end))) {
            end -= Character.charCount(value.codePointBefore(end));
        }
        String trimmed = value.substring(start, end);
        int length = trimmed.codePointCount(0, trimmed.length());
        if (length < 1 || length > maxLength) {
            throw ApiException.validation();
        }
        return trimmed;
    }

    private static boolean space(int cp) {
        return Character.isWhitespace(cp) || Character.isSpaceChar(cp);
    }
}

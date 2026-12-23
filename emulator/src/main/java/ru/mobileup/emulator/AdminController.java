package ru.mobileup.emulator;

import java.util.Set;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpHeaders;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;
import tools.jackson.databind.JsonNode;

@RestController
@Profile({"demo", "test"})
class AdminController {
    private final OperationService operations;
    private final ServiceCredentials credentials;

    AdminController(OperationService operations, ServiceCredentials credentials) {
        this.operations = operations;
        this.credentials = credentials;
    }

    @PutMapping("/admin/scenarios")
    public ResponseEntity<Void> setScenario(
            @RequestHeader(value = HttpHeaders.AUTHORIZATION, required = false) String auth,
            HttpServletRequest request) {
        credentials.authorizeAdmin(auth);
        JsonNode body = RequestValidation.body(request, Set.of("recipient", "mode"));
        String recipient = RequestValidation.text(body, "recipient", 120);
        if (!body.get("mode").isTextual()) {
            throw ApiException.validation();
        }
        ScenarioMode mode;
        try {
            mode = ScenarioMode.valueOf(body.get("mode").stringValue());
        } catch (IllegalArgumentException ex) {
            throw ApiException.validation();
        }
        operations.setScenario(recipient, mode);
        return ResponseEntity.noContent().build();
    }
}

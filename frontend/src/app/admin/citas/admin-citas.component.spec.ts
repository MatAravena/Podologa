import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting, HttpTestingController } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { vi } from 'vitest';

import { AdminCitasComponent } from './admin-citas.component';
import { AdminAuthService } from '../admin-auth/admin-auth.service';
import { CitaAdmin } from '../../services/citas/citas.service';
import { environment } from '../../../environments/environment';

const api = environment.apiUrl;

const CITA: CitaAdmin = {
  id: 1, fecha: '2027-01-10', hora: '10:00:00', duracion: 60, estado: 'pendiente',
  paciente_nombre: 'María García', paciente_email: null, paciente_telefono: null,
  servicio_nombre: 'Podología', precio_final: 30000, paciente_confirmo: null,
  confirmacion_48h_enviada: false, confirmacion_24h_enviada: false, sincronizada_calendar: false,
};

describe('AdminCitasComponent', () => {
  let fixture: ComponentFixture<AdminCitasComponent>;
  let component: AdminCitasComponent;
  let httpMock: HttpTestingController;
  const authSpy = { logout: vi.fn(), isLoggedIn: () => true, token: () => 'mock-token' };

  beforeEach(async () => {
    authSpy.logout.mockClear();
    await TestBed.configureTestingModule({
      imports: [AdminCitasComponent, NoopAnimationsModule],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: AdminAuthService, useValue: authSpy },
      ],
    }).compileComponents();

    httpMock = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(AdminCitasComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
    httpMock.expectOne(`${api}/admin/citas`).flush([CITA, { ...CITA, id: 2, estado: 'cancelada' }]);
    fixture.detectChanges();
  });

  afterEach(() => {
    httpMock.verify();
    vi.restoreAllMocks();
  });

  const botones = (i: number): string[] =>
    [...(fixture.nativeElement as HTMLElement).querySelectorAll('.ag-cita')[i].querySelectorAll('button')]
      .map(b => b.getAttribute('aria-label')!.split(' ')[0]);

  it('offers actions on open citas only', () => {
    expect(botones(0)).toEqual(['Sincronizar', 'Completar', 'Cancelar']);
    expect(botones(1)).toEqual([]);
  });

  it('completes a cita and keeps only the sync action', () => {
    component.completar(CITA);
    const req = httpMock.expectOne(`${api}/citas/1/estado`);
    expect(req.request.method).toBe('PATCH');
    expect(req.request.body).toEqual({ estado: 'completada' });
    req.flush({ estado: 'completada', google_event_id: null });
    fixture.detectChanges();
    expect(component.citas()[0].estado).toBe('completada');
    expect(botones(0)).toEqual(['Sincronizar']);
  });

  it('does not cancel without confirmation', () => {
    vi.spyOn(window, 'confirm').mockReturnValue(false);
    component.cancelar(CITA);
    httpMock.expectNone(`${api}/citas/1/estado`);
    expect(component.busy()).toBeNull();
  });

  it('shows the event as still in Calendar when cancelling could not delete it', () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    component.cancelar(CITA);
    httpMock.expectOne(`${api}/citas/1/estado`).flush({ estado: 'cancelada', google_event_id: 'evt' });
    expect(component.citas()[0]).toMatchObject({ estado: 'cancelada', sincronizada_calendar: true });
  });

  it('forces the Calendar sync', () => {
    component.sincronizar(CITA);
    httpMock.expectOne(`${api}/admin/citas/1/sync-calendar`).flush({ sincronizada_calendar: true });
    expect(component.citas()[0].sincronizada_calendar).toBe(true);
  });

  it('leaves the cita unchanged on error and logs out only on 401', () => {
    component.sincronizar(CITA);
    httpMock.expectOne(`${api}/admin/citas/1/sync-calendar`)
      .flush({ detail: 'Google Calendar no está configurado' }, { status: 503, statusText: 'x' });
    expect(component.citas()[0].sincronizada_calendar).toBe(false);
    expect(component.busy()).toBeNull();
    expect(authSpy.logout).not.toHaveBeenCalled();

    component.sincronizar(CITA);
    httpMock.expectOne(`${api}/admin/citas/1/sync-calendar`).flush({}, { status: 401, statusText: 'x' });
    expect(authSpy.logout).toHaveBeenCalled();
  });
});

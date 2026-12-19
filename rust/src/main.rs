use chrono::{Local, Timelike};
use eframe::{egui, NativeOptions};
use egui::Event;
use egui::ViewportBuilder;

use gtk::gdk::Display;
use gtk::prelude::MonitorExt;
use image::{imageops::FilterType, GenericImageView};
use serde::Deserialize;
use std::collections::HashMap;
use std::ffi::OsStr;
use std::fs;
use std::path::Path;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
// for system calls
// to launch in background
use tokio::runtime::Runtime;
mod weather;
use crate::weather::CurrentWeather;

// -----------------------------------------------
// Global parameters
// -----------------------------------------------
const PHOTO_UPDATE: u32 = 10; // in seconds
const PHOTO_TRANSITION_SECS: f32 = 1.0; // smooth 1s crossfade between photos
const WEATHER_UPDATE: u32 = 30; // in minutes
const PHOTO_SCAN_INTERVAL: f64 = 600.0; // 10 minutes scan
const DEFAULT_CURSOR_HIDE_SECS: f64 = 3.0; // hide idle mouse cursor after 3s
const CURSOR_WAKE_DISTANCE_PX: f32 = 6.0; // movement needed to re-show a hidden cursor
const HOME_STATUS_CHECK_INTERVAL_SECS: u64 = 5; // check local cache/xiaomi_status.json mtime
const SCREEN_SETTINGS_CHECK_INTERVAL_SECS: u64 = 1; // check local cache/screen_settings.json mtime
const PHOTO_LUMA_CHECK_INTERVAL_SECS: u64 = 5; // check uploads/.photo_luma.json mtime

#[derive(Debug, Clone, Deserialize)]
struct ScreenSettings {
    #[serde(default = "default_screen_mode")]
    mode: String,
    #[serde(default = "default_brightness_pct")]
    brightness_pct: u8,
    #[serde(default = "default_evening_brightness_pct")]
    evening_brightness_pct: u8,
    #[serde(default = "default_night_brightness_pct")]
    night_brightness_pct: u8,
    #[serde(default = "default_true")]
    adaptive_luma: bool,
    #[serde(default = "default_day_start")]
    day_start: String,
    #[serde(default = "default_night_start")]
    night_start: String,
    #[serde(default = "default_morning_ramp_min")]
    morning_ramp_min: u16,
}

impl Default for ScreenSettings {
    fn default() -> Self {
        Self {
            mode: default_screen_mode(),
            brightness_pct: default_brightness_pct(),
            evening_brightness_pct: default_evening_brightness_pct(),
            night_brightness_pct: default_night_brightness_pct(),
            adaptive_luma: true,
            day_start: default_day_start(),
            night_start: default_night_start(),
            morning_ramp_min: default_morning_ramp_min(),
        }
    }
}

fn default_screen_mode() -> String {
    "auto".to_string()
}

fn default_brightness_pct() -> u8 {
    100
}

fn default_evening_brightness_pct() -> u8 {
    70
}

fn default_night_brightness_pct() -> u8 {
    35
}

fn default_true() -> bool {
    true
}

fn default_day_start() -> String {
    "09:00".to_string()
}

fn default_night_start() -> String {
    "21:00".to_string()
}

fn default_morning_ramp_min() -> u16 {
    30
}

fn parse_hhmm_minutes(s: &str, fallback: f32) -> f32 {
    let mut parts = s.trim().split(':');
    if let (Some(h_str), Some(m_str)) = (parts.next(), parts.next()) {
        if let (Ok(h), Ok(m)) = (h_str.parse::<u32>(), m_str.parse::<u32>()) {
            if h < 24 && m < 60 {
                return (h * 60 + m) as f32;
            }
        }
    }
    fallback
}

#[derive(Debug, Clone, Copy)]
struct DimLevels {
    /// 0.0 (no dim) .. 0.97 (darkest) for the photo layer
    photo_dim: f32,
    /// 0.30 .. 1.0 brightness multiplier for the text overlay (dimmed at 0.5x of base photo dim)
    text_gain: f32,
}

#[derive(Debug, Clone, Default, Deserialize)]
struct XiaomiStatusSnapshot {
    #[serde(default)]
    updated_at: Option<u64>,
    #[serde(default)]
    summary: Option<HomeClimateSummary>,
}

#[derive(Debug, Clone, Default, Deserialize)]
struct HomeClimateSummary {
    room_temp_c: Option<f64>,
    room_humidity_pct: Option<i64>,
    humidifier_humidity_pct: Option<i64>,
    humidifier_on: Option<bool>,
    #[serde(default)]
    water_shortage: bool,
    purifier_on: Option<bool>,
    pm25: Option<i64>,
    pm10: Option<i64>,
    filter_pct: Option<i64>,
    any_light_on: Option<bool>,
}

impl HomeClimateSummary {
    fn has_any_metric(&self) -> bool {
        self.room_temp_c.is_some()
            || self.room_humidity_pct.is_some()
            || self.pm25.is_some()
            || self.pm10.is_some()
            || self.humidifier_on.is_some()
            || self.purifier_on.is_some()
    }
}


fn get_screen_size() -> [f64; 2] {
    if let Some(display) = Display::default() {
        if let Some(monitor) = display.primary_monitor() {
            let geometry = monitor.geometry();
            return [geometry.width() as f64, geometry.height() as f64];
        }
    }
    // Default fallback screen size
    [100.0, 100.0]
}

fn shadowed_button(label: &str) -> egui::Button<'_> {
    egui::Button::new(egui::RichText::new(label).size(32.0))
        .fill(egui::Color32::from_rgba_premultiplied(0, 0, 0, 64)) // Slightly transparent background
        .wrap()
}

fn main() -> Result<(), eframe::Error> {
    // Initialize GTK (this also initializes GDK)
    gtk::init().expect("Failed to initialize GTK");

    // Fetch screen size dynamically
    let screen_size = get_screen_size();

    let options = NativeOptions {
        viewport: ViewportBuilder::default()
            .with_inner_size(egui::Vec2::new(
                screen_size[0] as f32,
                screen_size[1] as f32,
            ))
            .with_fullscreen(true)
            .with_decorations(false),
        ..Default::default()
    };

    eframe::run_native(
        "Photo Viewer",
        options,
        Box::new(|cc| {
            egui_extras::install_image_loaders(&cc.egui_ctx);
            // Overlay text is display-only: selectable labels would grab the cursor (I-beam)
            cc.egui_ctx.style_mut(|s| s.interaction.selectable_labels = false);
            Ok(Box::new(PhotoApp::new()))
        }),
    )
}

struct PhotoApp {
    /// Shuffled playback order for on-screen slideshow
    photos: Vec<String>,
    /// Canonical sorted list used to detect directory additions/removals without false positives
    sorted_photos: Vec<String>,
    current_photo_index: usize,
    current_texture: Option<egui::TextureHandle>,
    previous_texture: Option<egui::TextureHandle>,
    transition_started: Option<Instant>,
    previous_photo_luma: f32,
    // Track which photo is actually loaded in the texture to avoid reloading
    loaded_photo_path: Option<String>,
    
    window_size: [u32; 2],
    weather_data: Option<CurrentWeather>,
    home_climate: Option<HomeClimateSummary>,
    screen_settings: ScreenSettings,
    photo_luma_map: HashMap<String, f32>,
    
    // Config
    uploads_path: String,
    wind_dirs_path: String,
    xiaomi_status_path: String,
    screen_settings_path: String,
    weather_box: String,
    weather_target: (f64, f64),
    cursor_hide_delay: Duration,
    
    // State
    last_photo_scan: f64,
    last_advance_ts: Option<i64>,
    last_weather_fetch_ts: Option<i64>,
    last_home_status_check: Option<Instant>,
    last_home_status_mtime: Option<SystemTime>,
    last_screen_settings_check: Option<Instant>,
    last_screen_settings_mtime: Option<SystemTime>,
    last_photo_luma_check: Option<Instant>,
    last_photo_luma_mtime: Option<SystemTime>,
    rng_state: u64,
    last_pointer_pos: Option<egui::Pos2>,
    last_pointer_activity: Instant,
    last_cursor_hide_assert: Instant,
    cursor_hidden: bool,
}

impl eframe::App for PhotoApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        ctx.request_repaint_after_secs(1.0); // update each second for time

        let screen_rect = ctx.input(|i| i.viewport_rect());
        self.window_size = [screen_rect.width() as u32, screen_rect.height() as u32];

        let local_time = Local::now();

        // Update photo every PHOTO_UPDATE seconds (once per timestamp second)
        let now_ts = local_time.timestamp();
        if local_time.second() % PHOTO_UPDATE == 0 && self.last_advance_ts != Some(now_ts) {
            self.last_advance_ts = Some(now_ts);
            if !self.photos.is_empty() {
                if self.current_photo_index + 1 < self.photos.len() {
                    self.current_photo_index += 1;
                } else {
                    let last_shown = self.photos.last().cloned();
                    shuffle_photos(&mut self.photos, &mut self.rng_state, last_shown.as_deref());
                    self.current_photo_index = 0;
                }
            }
        }

        // Update weather every WEATHER_UPDATE minutes OR if not yet loaded
        if ((local_time.minute() % WEATHER_UPDATE == 0 && local_time.second() == 0)
            && self.last_weather_fetch_ts != Some(now_ts))
            || self.weather_data.is_none()
        {
            self.last_weather_fetch_ts = Some(now_ts);
            self.fetch_weather_data();
        }

        // Refresh indoor Xiaomi climate & screen settings from local cache files (non-blocking)
        self.refresh_home_climate_if_needed();
        self.refresh_screen_settings_if_needed();
        self.refresh_photo_luma_if_needed();

        // Scan for new photos every 10 minutes
        let timestamp = local_time.timestamp() as f64;
        if timestamp - self.last_photo_scan > PHOTO_SCAN_INTERVAL {
            self.scan_for_new_photos();
            // Update last scan time
            self.last_photo_scan = timestamp;
        }

        // --- Keyboard & Pointer Activity Input ---
        let mut pointer_active = false;
        for event in &ctx.input(|input| input.events.clone()) {
            match event {
                Event::PointerMoved(pos) => {
                    // Ignore sensor jitter: while hidden, require a real move away from the hide anchor
                    let threshold_sq = if self.cursor_hidden {
                        CURSOR_WAKE_DISTANCE_PX * CURSOR_WAKE_DISTANCE_PX
                    } else {
                        0.25
                    };
                    let moved = match self.last_pointer_pos {
                        Some(prev) => (*pos - prev).length_sq() > threshold_sq,
                        None => !self.cursor_hidden,
                    };
                    if moved {
                        self.last_pointer_pos = Some(*pos);
                        pointer_active = true;
                    } else if self.last_pointer_pos.is_none() {
                        self.last_pointer_pos = Some(*pos);
                    }
                }
                Event::PointerButton { .. } | Event::MouseWheel { .. } => {
                    pointer_active = true;
                }
                Event::Key { key, pressed, .. } if *pressed => {
                    match key {
                        egui::Key::Escape => {
                            ctx.request_repaint();
                            std::process::exit(0);
                        }
                        egui::Key::ArrowLeft => {
                            if !self.photos.is_empty() {
                                if self.current_photo_index > 0 {
                                    self.current_photo_index -= 1;
                                } else {
                                    self.current_photo_index = self.photos.len() - 1;
                                }
                            }
                        }
                        egui::Key::ArrowRight => {
                            if !self.photos.is_empty() {
                                if self.current_photo_index + 1 < self.photos.len() {
                                    self.current_photo_index += 1;
                                } else {
                                    self.current_photo_index = 0;
                                }
                            }
                        }
                        _ => {}
                    }
                }
                _ => {}
            }
        }

        if pointer_active {
            self.last_pointer_activity = Instant::now();
            if self.cursor_hidden {
                self.cursor_hidden = false;
                println!("Cursor shown (pointer activity)");
                ctx.send_viewport_cmd(egui::ViewportCommand::CursorVisible(true));
            }
        }

        // --- Ensure Current Image is Loaded ---
        // If we have photos, make sure the current one is loaded into the texture
        if !self.photos.is_empty() {
            let target_path = &self.photos[self.current_photo_index];
            
            // Check if we need to load/reload
            let needs_load = match &self.loaded_photo_path {
                Some(path) => path != target_path,
                None => true,
            };

            if needs_load {
                self.load_photo(ctx, target_path.clone());
            }
        }


        // Compute smooth 1s crossfade progress (smoothstep) and free previous texture once done
        let transition_alpha: f32 = if let Some(started) = self.transition_started {
            let t = (started.elapsed().as_secs_f32() / PHOTO_TRANSITION_SECS).clamp(0.0, 1.0);
            if t < 1.0 {
                ctx.request_repaint();
                t * t * (3.0 - 2.0 * t)
            } else {
                self.previous_texture = None;
                self.transition_started = None;
                1.0
            }
        } else {
            1.0
        };

        let target_luma = self.current_photo_luma();
        let effective_luma = if transition_alpha < 1.0 {
            self.previous_photo_luma + (target_luma - self.previous_photo_luma) * transition_alpha
        } else {
            target_luma
        };
        let any_light_on = self.home_climate.as_ref().and_then(|h| h.any_light_on);
        let mins_of_day = local_time.hour() as f32 * 60.0
            + local_time.minute() as f32
            + local_time.second() as f32 / 60.0;
        let dim = compute_dim_levels(&self.screen_settings, mins_of_day, any_light_on, effective_luma);

        egui::CentralPanel::default().show(ctx, |ui| {
            if self.photos.is_empty() {
                 self.scan_for_new_photos();
                if self.photos.is_empty() {
                    ui.label(format!("No photos found in the {} directory.", self.uploads_path));
                    return;
                }
            }

            // --- Display Image (with 1s smooth crossfade) ---
            let uv = egui::Rect::from_min_max(egui::pos2(0.0, 0.0), egui::pos2(1.0, 1.0));
            if transition_alpha < 1.0 {
                if let Some(prev_tex) = &self.previous_texture {
                    ui.painter().image(prev_tex.id(), screen_rect, uv, egui::Color32::WHITE);
                }
                if let Some(texture) = &self.current_texture {
                    let a = (transition_alpha * 255.0).round().clamp(0.0, 255.0) as u8;
                    ui.painter().image(
                        texture.id(),
                        screen_rect,
                        uv,
                        egui::Color32::from_white_alpha(a),
                    );
                }
            } else if let Some(texture) = &self.current_texture {
                ui.painter().image(texture.id(), screen_rect, uv, egui::Color32::WHITE);
            }

            // --- Dim Photo Layer Only (quadratic curve + precomputed per-photo luma) ---
            if dim.photo_dim > 0.004 {
                let alpha = (dim.photo_dim * 255.0).round().clamp(0.0, 248.0) as u8;
                ui.painter().rect_filled(
                    screen_rect,
                    0.0,
                    egui::Color32::from_rgba_unmultiplied(0, 0, 0, alpha),
                );
            }

            // --- UI Navigation Buttons ---
             ui.scope_builder(egui::UiBuilder::new().max_rect(screen_rect), |ui| {
                if ui
                    .put(
                        egui::Rect::from_min_max(
                            egui::pos2(screen_rect.left() + 5.0, screen_rect.center().y - 20.0),
                            egui::pos2(screen_rect.left() + 65.0, screen_rect.center().y + 20.0),
                        ),
                        shadowed_button("<"),
                    )
                    .clicked()
                {
                   if !self.photos.is_empty() {
                        if self.current_photo_index > 0 {
                            self.current_photo_index -= 1;
                        } else {
                            self.current_photo_index = self.photos.len() - 1;
                        }
                    }
                }

                if ui
                    .put(
                        egui::Rect::from_min_max(
                            egui::pos2(screen_rect.right() - 65.0, screen_rect.center().y - 20.0),
                            egui::pos2(screen_rect.right() - 5.0, screen_rect.center().y + 20.0),
                        ),
                        shadowed_button(">"),
                    )
                    .clicked()
                {
                    if !self.photos.is_empty() {
                        if self.current_photo_index + 1 < self.photos.len() {
                            self.current_photo_index += 1;
                        } else {
                            self.current_photo_index = 0;
                        }
                    }
                }
            });

            // Display current time, weather and indoor climate (dimmed at 0.5x of base photo dim)
            self.render_info_panel(ui, screen_rect, &local_time, dim.text_gain);
        });

        // Auto-hide mouse cursor after idle delay (applied after UI widgets so hover cursors don't override it)
        if self.last_pointer_activity.elapsed() >= self.cursor_hide_delay {
            if !self.cursor_hidden {
                self.cursor_hidden = true;
                self.last_cursor_hide_assert = Instant::now();
                println!("Cursor hidden after {:.1}s idle", self.cursor_hide_delay.as_secs_f64());
                ctx.send_viewport_cmd(egui::ViewportCommand::CursorVisible(false));
            } else if self.last_cursor_hide_assert.elapsed() >= Duration::from_secs(2) {
                // Re-assert periodically in case the compositor/Xwayland restored the cursor
                self.last_cursor_hide_assert = Instant::now();
                ctx.send_viewport_cmd(egui::ViewportCommand::CursorVisible(false));
            }
            ctx.set_cursor_icon(egui::CursorIcon::None);
        }
    }
}

impl PhotoApp {
    fn new() -> Self {
        // Default python path assuming running from build dir and venv is set up
        let uploads_path = std::env::var("APP_UPLOADS_DIR").unwrap_or_else(|_| "assets/uploads".to_string());
        let wind_dirs_path = std::env::var("APP_WIND_DIRS_DIR").unwrap_or_else(|_| "assets/wind_dirs".to_string());
        let xiaomi_status_path = std::env::var("APP_XIAOMI_STATUS_FILE")
            .unwrap_or_else(|_| "cache/xiaomi_status.json".to_string());
        let screen_settings_path = std::env::var("APP_SCREEN_SETTINGS_FILE")
            .unwrap_or_else(|_| "cache/screen_settings.json".to_string());
        
        let weather_box = std::env::var("APP_WEATHER_MAP_BOX").unwrap_or_else(|_| "76.88,43.21,76.96,43.24".to_string());
        let weather_target_str = std::env::var("APP_WEATHER_TARGET_PLACE").unwrap_or_else(|_| "43.2389,76.8897".to_string());
        
        let parts: Vec<&str> = weather_target_str.split(',').collect();
        let weather_target = if parts.len() == 2 {
            (parts[0].trim().parse().unwrap_or(43.2389), parts[1].trim().parse().unwrap_or(76.8897))
        } else {
            (43.2389, 76.8897)
        };

        let cursor_hide_secs = std::env::var("APP_CURSOR_HIDE_SECS")
            .ok()
            .and_then(|v| v.trim().parse::<f64>().ok())
            .filter(|&s| s >= 0.5)
            .unwrap_or(DEFAULT_CURSOR_HIDE_SECS);

        Self {
            photos: Vec::new(),
            sorted_photos: Vec::new(),
            current_photo_index: 0,
            current_texture: None,
            previous_texture: None,
            transition_started: None,
            previous_photo_luma: 0.45,
            loaded_photo_path: None,
            window_size: [0, 0],
            weather_data: None,
            home_climate: None,
            screen_settings: ScreenSettings::default(),
            photo_luma_map: HashMap::new(),
            uploads_path,
            wind_dirs_path,
            xiaomi_status_path,
            screen_settings_path,
            weather_box,
            weather_target,
            cursor_hide_delay: Duration::from_secs_f64(cursor_hide_secs),
            last_photo_scan: 0.0,
            last_advance_ts: None,
            last_weather_fetch_ts: None,
            last_home_status_check: None,
            last_home_status_mtime: None,
            last_screen_settings_check: None,
            last_screen_settings_mtime: None,
            last_photo_luma_check: None,
            last_photo_luma_mtime: None,
            rng_state: seed_rng_state(),
            last_pointer_pos: None,
            last_pointer_activity: Instant::now(),
            last_cursor_hide_assert: Instant::now(),
            cursor_hidden: false,
        }
    }
    
    fn render_info_panel(&self, ui: &mut egui::Ui, screen_rect: egui::Rect, local_time: &chrono::DateTime<Local>, text_gain: f32) {
         let current_time = local_time.format("%H:%M:%S").to_string();
            ui.scope_builder(
                egui::UiBuilder::new().max_rect(egui::Rect::from_min_max(
                    egui::pos2(screen_rect.right() - 670.0, screen_rect.top() + 50.0),
                    egui::pos2(screen_rect.right() - 90.0, screen_rect.bottom() - 40.0),
                )),
                |ui| {
                    let bg_color = egui::Color32::from_rgba_premultiplied(0, 0, 0, 128);
                    // Blend subtly toward warm tint in dark modes so night text is gentle on the eyes
                    let g = text_gain.clamp(0.15, 1.0);
                    let warmth = ((1.0 - g) * 2.0).clamp(0.0, 1.0);
                    let base_r = 255.0 - warmth * 12.0;
                    let base_g = 255.0 - warmth * 26.0;
                    let base_b = 255.0 - warmth * 48.0;
                    let text_color = egui::Color32::from_rgb(
                        (base_r * g).round() as u8,
                        (base_g * g).round() as u8,
                        (base_b * g).round() as u8,
                    );
                    let warn_color = egui::Color32::from_rgb(
                        (255.0 * g).round() as u8,
                        (196.0 * g).round() as u8,
                        (86.0 * g).round() as u8,
                    );

                    ui.label(
                        egui::RichText::new(format!("{}\n", current_time))
                            .size(48.0)
                            .strong()
                            .color(text_color)
                            .background_color(bg_color),
                    );
                    if let Some(weather) = &self.weather_data {
                        ui.label(
                            egui::RichText::new(format!(
                                "{}, {}°C",
                                weather.condition.clone().unwrap_or_else(|| "--".to_string()),
                                weather.temperature.unwrap_or(-99.0)
                            ))
                            .size(32.0).strong().color(text_color).background_color(bg_color),
                        );
                        ui.label(
                            egui::RichText::new(format!(
                                "AQI: {}, PM2.5 {}µg/m³",
                                weather.aqi.unwrap_or(0),
                                weather.concentration.unwrap_or(0.0)
                            ))
                            .size(32.0).strong().color(text_color).background_color(bg_color),
                        );
                        ui.label(
                            egui::RichText::new(format!(
                                "Humidity: {}%",
                                weather.humidity.unwrap_or(0)
                            ))
                            .size(32.0).strong().color(text_color).background_color(bg_color),
                        );
                        ui.label(
                            egui::RichText::new(format!(
                                "Pressure: {} mmHg",
                                weather.pressure.unwrap_or(0.0)
                            ))
                            .size(32.0).strong().color(text_color).background_color(bg_color),
                        );
                        ui.horizontal(|ui| {
                            if let Some(wind) = &weather.wind {
                                if let Ok(cwd) = std::env::current_dir() {
                                    let dir_int = wind.direction.unwrap_or(0.0) as u16; 
                                    let path = cwd.join(&self.wind_dirs_path).join(format!("{}.svg", dir_int));
                                    if let Ok(bytes) = fs::read(&path) {
                                        ui.add(egui::Image::from_bytes(format!("bytes://{}.svg", dir_int), bytes).fit_to_original_size(1.0));
                                    }
                                }
                            }
                            ui.label(
                                egui::RichText::new(format!(
                                    "{} m/s",
                                    weather.wind.as_ref().map(|w| w.speed.unwrap_or(0.0)).unwrap_or(0.0)
                                ))
                                .size(32.0).strong().line_height(Some(32.0)).color(text_color).background_color(bg_color),
                            )
                        });
                    } else {
                        ui.label("Fetching weather data...");
                    }

                    if let Some(home) = &self.home_climate {
                        if home.has_any_metric() {
                            ui.add_space(10.0);
                            for (line, is_warn) in format_home_climate_lines(home) {
                                ui.label(
                                    egui::RichText::new(line)
                                        .size(28.0)
                                        .strong()
                                        .color(if is_warn { warn_color } else { text_color })
                                        .background_color(bg_color),
                                );
                            }
                        }
                    }
                },
            );
    }

    fn refresh_home_climate_if_needed(&mut self) {
        let should_check = match self.last_home_status_check {
            Some(prev) => prev.elapsed() >= Duration::from_secs(HOME_STATUS_CHECK_INTERVAL_SECS),
            None => true,
        };
        if !should_check {
            return;
        }
        self.last_home_status_check = Some(Instant::now());

        let meta = match fs::metadata(&self.xiaomi_status_path) {
            Ok(m) => m,
            Err(_) => return,
        };
        let mtime = meta.modified().ok();
        if mtime.is_some() && mtime == self.last_home_status_mtime {
            return;
        }

        if let Ok(raw) = fs::read_to_string(&self.xiaomi_status_path) {
            if let Ok(parsed) = serde_json::from_str::<XiaomiStatusSnapshot>(&raw) {
                let _ = parsed.updated_at;
                self.home_climate = parsed.summary;
                self.last_home_status_mtime = mtime;
            }
        }
    }

    fn refresh_screen_settings_if_needed(&mut self) {
        let should_check = match self.last_screen_settings_check {
            Some(prev) => prev.elapsed() >= Duration::from_secs(SCREEN_SETTINGS_CHECK_INTERVAL_SECS),
            None => true,
        };
        if !should_check {
            return;
        }
        self.last_screen_settings_check = Some(Instant::now());

        let meta = match fs::metadata(&self.screen_settings_path) {
            Ok(m) => m,
            Err(_) => return,
        };
        let mtime = meta.modified().ok();
        if mtime.is_some() && mtime == self.last_screen_settings_mtime {
            return;
        }

        if let Ok(raw) = fs::read_to_string(&self.screen_settings_path) {
            if let Ok(parsed) = serde_json::from_str::<ScreenSettings>(&raw) {
                self.screen_settings = parsed;
                self.last_screen_settings_mtime = mtime;
            }
        }
    }

    fn refresh_photo_luma_if_needed(&mut self) {
        let should_check = match self.last_photo_luma_check {
            Some(prev) => prev.elapsed() >= Duration::from_secs(PHOTO_LUMA_CHECK_INTERVAL_SECS),
            None => true,
        };
        if !should_check {
            return;
        }
        self.last_photo_luma_check = Some(Instant::now());

        let luma_path = Path::new(&self.uploads_path).join(".photo_luma.json");
        let meta = match fs::metadata(&luma_path) {
            Ok(m) => m,
            Err(_) => return,
        };
        let mtime = meta.modified().ok();
        if mtime.is_some() && mtime == self.last_photo_luma_mtime {
            return;
        }

        if let Ok(raw) = fs::read_to_string(&luma_path) {
            if let Ok(parsed) = serde_json::from_str::<HashMap<String, f32>>(&raw) {
                self.photo_luma_map = parsed;
                self.last_photo_luma_mtime = mtime;
            }
        }
    }

    fn current_photo_luma(&self) -> f32 {
        self.loaded_photo_path
            .as_deref()
            .and_then(|p| Path::new(p).file_name().and_then(OsStr::to_str))
            .and_then(|name| self.photo_luma_map.get(name).copied())
            .unwrap_or(0.45)
    }

    fn fetch_weather_data(&mut self) {
        let bbox = self.weather_box.clone();
        let (lat, lon) = self.weather_target;

        let rt = Runtime::new().unwrap();
        
        println!("Fetching weather for bbox: {}, target: {}, {}", bbox, lat, lon);

        match rt.block_on(weather::fetch_weather(&bbox, lat, lon)) {
            Ok(weather) => {
                println!("Weather fetched successfully: {:?}", weather);
                self.weather_data = Some(weather);
            },
            Err(e) => {
                eprintln!("Failed to fetch weather: {}", e);
                self.weather_data = Some(CurrentWeather {
                    condition: Some("no data".to_string()),
                    temperature: None,
                    humidity: None,
                    wind: None,
                    pressure: None,
                    aqi: None,
                    concentration: None,
                });
            }
        }
    }

    fn scan_for_new_photos(&mut self) {
        let directory = self.uploads_path.clone();
        if let Ok(entries) = fs::read_dir(&directory) {
            let mut new_sorted = Vec::new();
            for entry in entries {
                if let Ok(entry) = entry {
                    if let Some(ext) = Path::new(&entry.path()).extension().and_then(OsStr::to_str) {
                        if ["jpg", "jpeg", "png", "webp"].iter().any(|&e| e.eq_ignore_ascii_case(ext)) {
                            new_sorted.push(entry.path().display().to_string());
                        }
                    }
                }
            }

            // Canonical alphabetical list to detect real additions/deletions on disk
            new_sorted.sort();

            if new_sorted != self.sorted_photos {
                println!("Photos updated. Found {} photos (shuffled for display).", new_sorted.len());
                let prev_shown = self.loaded_photo_path.clone();
                let mut shuffled = new_sorted.clone();
                if self.rng_state == 0 {
                    self.rng_state = seed_rng_state();
                }
                shuffle_photos(&mut shuffled, &mut self.rng_state, prev_shown.as_deref());

                self.sorted_photos = new_sorted;
                self.photos = shuffled;
                self.current_photo_index = 0;
            }
        } else {
            eprintln!("Failed to read directory: {}", directory);
        }
    }

    fn load_photo(&mut self, ctx: &egui::Context, photo_path: String) {
        if let Ok(image) = image::open(&photo_path) {
            let (orig_width, orig_height) = image.dimensions();
            let target_aspect = self.window_size[0] as f32 / self.window_size[1] as f32;
            let orig_aspect = orig_width as f32 / orig_height as f32;

            let (crop_width, crop_height) = if orig_aspect > target_aspect {
                // Image is wider than screen
                let crop_width = (orig_height as f32 * target_aspect) as u32;
                (crop_width, orig_height)
            } else {
                // Image is taller than screen
                let crop_height = (orig_width as f32 / target_aspect) as u32;
                (orig_width, crop_height)
            };

            let crop_x = (orig_width - crop_width) / 2;
            let crop_y = (orig_height - crop_height) / 2;

            let cropped_image = image.crop_imm(crop_x, crop_y, crop_width, crop_height);
            
            // Resize to exact window size
            let resized_image = cropped_image.resize_exact(
                self.window_size[0],
                self.window_size[1],
                FilterType::Triangle, // Better quality than Nearest
            );

            let size = resized_image.dimensions();
            let image_buffer = resized_image.to_rgba8();
            
            let color_image = egui::ColorImage::from_rgba_unmultiplied(
                [size.0 as usize, size.1 as usize],
                &image_buffer,
            );

            let texture = ctx.load_texture(
                &photo_path,
                color_image,
                egui::TextureOptions::default(),
            );

            self.previous_photo_luma = self.current_photo_luma();
            self.previous_texture = self.current_texture.take();
            if self.previous_texture.is_some() {
                self.transition_started = Some(Instant::now());
            }
            self.current_texture = Some(texture);
            self.loaded_photo_path = Some(photo_path);
            
            // println!("Loaded photo: {}", self.loaded_photo_path.as_ref().unwrap());
        } else {
            eprintln!("Failed to open image: {}", photo_path);
            // Optionally remove from list if it fails to load? 
            // or just show nothing/error placeholder.
        }
    }
}

fn compute_dim_levels(
    settings: &ScreenSettings,
    mins_of_day: f32,
    any_light_on: Option<bool>,
    photo_luma: f32,
) -> DimLevels {
    let base_b: f32 = if settings.mode == "manual" {
        (settings.brightness_pct.clamp(10, 100) as f32) / 100.0
    } else {
        let dark_pct = if any_light_on.unwrap_or(false) {
            settings.evening_brightness_pct.clamp(10, 100) as f32
        } else {
            settings.night_brightness_pct.clamp(10, 100) as f32
        };

        let day_start = parse_hhmm_minutes(&settings.day_start, 540.0);
        let night_start = parse_hhmm_minutes(&settings.night_start, 1260.0);
        let ramp_min = (settings.morning_ramp_min.min(120)) as f32;
        let ramp_start = (day_start - ramp_min / 2.0).rem_euclid(1440.0);
        let ramp_end = (day_start + ramp_min / 2.0).rem_euclid(1440.0);

        let since_ramp_start = (mins_of_day - ramp_start).rem_euclid(1440.0);
        let day_len = (night_start - ramp_end).rem_euclid(1440.0);
        let since_ramp_end = (mins_of_day - ramp_end).rem_euclid(1440.0);

        if ramp_min > 0.0 && since_ramp_start < ramp_min {
            // Smooth morning ramp centered on day_start (e.g. 08:45 .. 09:15)
            let t = since_ramp_start / ramp_min;
            (dark_pct + (100.0 - dark_pct) * t) / 100.0
        } else if since_ramp_end < day_len {
            // Day
            1.0
        } else {
            // Evening (lamp on) or Night (lamps off)
            dark_pct / 100.0
        }
    };

    // Quadratic perceptual curve: b^2
    let base_gain = (base_b * base_b).clamp(0.01, 1.0);
    let base_dim = 1.0 - base_gain;

    // Adapt photo dimming using precomputed photo brightness (brighter photo -> stronger dim)
    let photo_gain = if settings.adaptive_luma && base_b < 0.999 {
        let dim_strength = 1.0 - base_b;
        let raw_ratio = (0.45 / photo_luma.max(0.12)).clamp(0.45, 1.65);
        let luma_factor = 1.0 + (raw_ratio - 1.0) * dim_strength;
        (base_gain * luma_factor).clamp(0.03, 1.0)
    } else {
        base_gain
    };

    let photo_dim = (1.0 - photo_gain).clamp(0.0, 0.97);
    // Text dimming is 0.7x of the base photo dimming
    let text_dim = (0.7 * base_dim).clamp(0.0, 0.85);

    DimLevels {
        photo_dim,
        text_gain: 1.0 - text_dim,
    }
}

fn format_home_climate_lines(home: &HomeClimateSummary) -> Vec<(String, bool)> {
    let mut lines = Vec::new();

    // Line 1: Indoor temperature & humidity
    let mut climate_parts = Vec::new();
    if let Some(temp) = home.room_temp_c {
        climate_parts.push(format!("{:.1}°C", temp));
    }
    if let Some(hum) = home.room_humidity_pct {
        climate_parts.push(format!("Hum: {}%", hum));
    }
    if !climate_parts.is_empty() {
        lines.push((format!("Home: {}", climate_parts.join(", ")), false));
    }

    // Line 2: Indoor air quality (PM2.5 / PM10)
    let mut air_parts = Vec::new();
    if let Some(pm25) = home.pm25 {
        air_parts.push(format!("PM2.5: {}µg/m³", pm25));
    }
    if let Some(pm10) = home.pm10 {
        air_parts.push(format!("PM10: {}µg/m³", pm10));
    }
    if !air_parts.is_empty() {
        let high_pm = home.pm25.unwrap_or(0) > 35 || home.pm10.unwrap_or(0) > 75;
        lines.push((format!("Home {}", air_parts.join(", ")), high_pm));
    }

    // Line 3: Humidifier / filter alerts & status
    let mut status_parts = Vec::new();
    let mut warn = false;
    if home.water_shortage {
        status_parts.push("! Humidifier: No water".to_string());
        warn = true;
    } else if let Some(h_on) = home.humidifier_on {
        if h_on {
            if let Some(hh) = home.humidifier_humidity_pct {
                status_parts.push(format!("Humidifier: On ({}%)", hh));
            } else {
                status_parts.push("Humidifier: On".to_string());
            }
        } else {
            status_parts.push("Humidifier: Off".to_string());
        }
    }

    if let Some(filter_pct) = home.filter_pct {
        if filter_pct <= 15 {
            warn = true;
        }
        status_parts.push(format!("Filter: {}%", filter_pct));
    }

    if !status_parts.is_empty() {
        lines.push((status_parts.join(" | "), warn));
    }

    lines
}

fn seed_rng_state() -> u64 {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos() as u64)
        .unwrap_or(0x9E37_79B9_7F4A_7C15);
    let pid = std::process::id() as u64;
    let mut s = nanos ^ (pid.wrapping_mul(0xBF58_476D_1CE4_E5B9));
    if s == 0 {
        s = 0x9E37_79B9_7F4A_7C15;
    }
    splitmix64(&mut s)
}

fn splitmix64(state: &mut u64) -> u64 {
    *state = state.wrapping_add(0x9E37_79B9_7F4A_7C15);
    let mut z = *state;
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

fn shuffle_photos(photos: &mut [String], rng_state: &mut u64, avoid_first: Option<&str>) {
    let len = photos.len();
    if len <= 1 {
        return;
    }
    for i in (1..len).rev() {
        let j = (splitmix64(rng_state) as usize) % (i + 1);
        photos.swap(i, j);
    }
    if let Some(prev) = avoid_first {
        if photos[0] == prev {
            let swap_idx = 1 + ((splitmix64(rng_state) as usize) % (len - 1));
            photos.swap(0, swap_idx);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shuffle_preserves_elements_and_avoids_immediate_repeat() {
        let orig: Vec<String> = (0..25).map(|i| format!("IMG_{:04}.webp", i)).collect();
        let mut items = orig.clone();
        let mut rng = 123456789_u64;

        shuffle_photos(&mut items, &mut rng, Some("IMG_0000.webp"));
        assert_eq!(items.len(), orig.len());
        assert_ne!(items, orig, "Shuffled order should differ from alphabetical");

        let mut sorted_back = items.clone();
        sorted_back.sort();
        assert_eq!(sorted_back, orig, "Shuffle must be a permutation of all photos");

        for _ in 0..50 {
            let last = items.last().cloned().unwrap();
            shuffle_photos(&mut items, &mut rng, Some(&last));
            assert_ne!(items[0], last, "First photo of new cycle must not repeat last shown");
        }
    }

    #[test]
    fn formats_home_climate_lines_with_alerts() {
        let raw = r#"{
            "updated_at": 1797594342,
            "summary": {
                "room_temp_c": 21.4,
                "room_humidity_pct": 26,
                "humidifier_humidity_pct": 68,
                "humidifier_on": false,
                "water_shortage": false,
                "purifier_on": true,
                "pm25": 10,
                "pm10": 1,
                "filter_pct": 7
            }
        }"#;
        let parsed: XiaomiStatusSnapshot = serde_json::from_str(raw).unwrap();
        let summary = parsed.summary.unwrap();
        let lines = format_home_climate_lines(&summary);
        assert_eq!(lines.len(), 3);
        assert_eq!(lines[0], ("Home: 21.4°C, Hum: 26%".to_string(), false));
        assert_eq!(lines[1], ("Home PM2.5: 10µg/m³, PM10: 1µg/m³".to_string(), false));
        assert_eq!(lines[2], ("Humidifier: Off | Filter: 7%".to_string(), true));

        let mut dry = summary.clone();
        dry.water_shortage = true;
        let dry_lines = format_home_climate_lines(&dry);
        assert_eq!(dry_lines[2], ("! Humidifier: No water | Filter: 7%".to_string(), true));
    }

    #[test]
    fn computes_quadratic_auto_schedule_and_adaptive_photo_luma() {
        let cfg = ScreenSettings::default(); // auto, evening=70, night=35, adaptive_luma=true

        // Daytime (14:00 = 840m): no dimming
        let day = compute_dim_levels(&cfg, 840.0, Some(false), 0.85);
        assert!(day.photo_dim < 0.001);
        assert!((day.text_gain - 1.0).abs() < 0.001);

        // Night (23:00 = 1380m), lamps off: brighter photo dimmed more than darker photo, text dimmed 0.7x
        let night_bright = compute_dim_levels(&cfg, 1380.0, Some(false), 0.85);
        let night_dark = compute_dim_levels(&cfg, 1380.0, Some(false), 0.18);
        assert!(night_bright.photo_dim > night_dark.photo_dim);
        // Base gain = 0.35^2 = 0.1225 -> base_dim = 0.8775 -> text_dim = 0.61425 -> text_gain ~= 0.38575
        assert!((night_bright.text_gain - 0.38575).abs() < 0.01);
        assert!((night_dark.text_gain - night_bright.text_gain).abs() < 0.001);

        // Evening (23:00 = 1380m), lamp on: brighter than night
        let evening = compute_dim_levels(&cfg, 1380.0, Some(true), 0.45);
        assert!(evening.photo_dim < night_bright.photo_dim);

        // Morning ramp midpoint (09:00 = 540m): halfway between 35% and 100% -> 67.5%
        let ramp_mid = compute_dim_levels(&cfg, 540.0, Some(false), 0.45);
        let expected_b = 0.675_f32;
        let expected_dim = 1.0 - expected_b * expected_b;
        assert!((ramp_mid.photo_dim - expected_dim).abs() < 0.02);
    }
}



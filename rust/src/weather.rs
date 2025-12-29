use serde::Deserialize;
use std::error::Error;
use regex::Regex;
use reqwest::Client;


#[derive(Deserialize, Debug, Clone)]
pub struct Wind {
    pub speed: Option<f64>,
    pub direction: Option<f64>,
}

#[derive(Deserialize, Debug, Clone)]
pub struct Pollutant {
    #[serde(rename = "pollutantName")]
    pub name: String,
    pub concentration: f64,
}

#[derive(Deserialize, Debug, Clone)]
pub struct CurrentRaw {
    pub condition: Option<String>,
    pub temperature: Option<f64>,
    pub humidity: Option<f64>,
    pub pressure: Option<f64>,
    pub wind: Option<Wind>,
    pub aqi: Option<u32>,
    pub pollutants: Option<Vec<Pollutant>>,
}

#[derive(Deserialize, Debug)]
pub struct Coordinates {
    pub latitude: f64,
    pub longitude: f64,
}

#[derive(Deserialize, Debug)]
#[allow(dead_code)]
pub struct StationResponse {
    pub id: String,
    pub current: Option<CurrentRaw>,
    pub coordinates: Option<Coordinates>,
}

// Struct used by the main app
#[derive(Debug, Clone, Deserialize)]
pub struct CurrentWeather {
    pub condition: Option<String>,
    pub temperature: Option<f64>,
    pub humidity: Option<u8>,
    pub wind: Option<Wind>,
    pub pressure: Option<f64>,
    pub aqi: Option<u32>,
    pub concentration: Option<f64>,
}

pub async fn fetch_weather(bbox: &str, target_lat: f64, target_lon: f64) -> Result<CurrentWeather, Box<dyn Error>> {
    // 1. Fetch UIDs from Cluster API
    // Using system curl to bypass WAF issues
    let encoded_bbox = bbox.replace(",", "%2C");
    let cluster_url = format!(
        "https://www.iqair.com/api/getClusters.data?bbox={}&zoomLevel=13&_routes=routes%2Fapi.getClusters",
        encoded_bbox
    );

    println!("Requesting cluster data via curl: {}", cluster_url);
    let output = std::process::Command::new("curl")
        .arg("--silent")
        .arg("-H").arg("User-Agent: curl/7.74.0")
        .arg(&cluster_url)
        .output()?;
    
    if !output.status.success() {
        return Err(format!("Curl failed with status: {}", output.status).into());
    }

    let cluster_resp = String::from_utf8(output.stdout)?;
    println!("Response body len: {}", cluster_resp.len());
    println!("Cluster response: {}", cluster_resp);
    
    // 2. Extract UIDs
    let re = Regex::new(r#""([0-9a-fA-F]{20,24})""#)?;
    let mut uids: Vec<String> = Vec::new();
    println!("Cluster response: {}", cluster_resp);
    for cap in re.captures_iter(&cluster_resp) {
        println!("Found UID: {}", cap.get(1).unwrap().as_str());
        if let Some(matched) = cap.get(1) {
            let uid = matched.as_str().to_string();
            // deduplicate
            if !uids.contains(&uid) {
                uids.push(uid);
            }
        }
    }
    


    // 3. Fetch Data for each UID
    let mut station_data: Vec<(StationResponse, f64)> = Vec::new(); // (data, distance)

    println!("Fetching data for {} stations", uids.len());
    for uid in uids {
        let station_url = format!(
            "https://website-api.airvisual.com/v1/stations/{}?fields=livecam,analysis,fires&units.temperature=celsius&units.distance=kilometer&units.pressure=millibar&units.system=metric&AQI=US&language=en",
            uid
        );
        
        println!("Requesting station via curl {}: {}", uid, station_url);
        let output = std::process::Command::new("curl")
            .arg("--silent")
            .arg("-H").arg("User-Agent: curl/7.74.0")
            .arg(&station_url)
            .output();

        match output {
             Ok(out) if out.status.success() => {
                 if let Ok(json_str) = String::from_utf8(out.stdout) {
                      if let Ok(data) = serde_json::from_str::<StationResponse>(&json_str) {
                          if let (Some(coords), Some(_)) = (&data.coordinates, &data.current) {
                                let dist = haversine_distance(target_lat, target_lon, coords.latitude, coords.longitude);
                                station_data.push((data, dist));
                            }
                      } else {
                          println!("Failed to parse station response for {}", uid);
                      }
                 }
            }
            Ok(out) => println!("Curl failed for station {}: {}", uid, out.status),
            Err(e) => println!("Failed to execute curl for station {}: {}", uid, e),
        }
    }

    if station_data.is_empty() {
        println!("No weather station data found.");
        return Err("No weather data found".into());
    }

    // 4. Approximate (IDW)
    let approx = approximate_weather(&station_data);
    Ok(approx)
}

fn haversine_distance(lat1: f64, lon1: f64, lat2: f64, lon2: f64) -> f64 {
    let r = 6371.0; // Earth radius in km
    let dlat = (lat2 - lat1).to_radians();
    let dlon = (lon2 - lon1).to_radians();
    let a = (dlat / 2.0).sin().powi(2)
        + lat1.to_radians().cos() * lat2.to_radians().cos() * (dlon / 2.0).sin().powi(2);
    let c = 2.0 * a.sqrt().atan2((1.0 - a).sqrt());
    r * c
}

fn approximate_weather(stations: &[(StationResponse, f64)]) -> CurrentWeather {
    // Inverse Distance Weighting (p=2)
    // If any distance is very small (near 0), return that station directly.
    for (station, dist) in stations {
        if *dist < 0.1 {
            return convert_raw(station.current.as_ref().unwrap().clone());
        }
    }

    let p = 2.0;
    let mut numerator_temp = 0.0;
    let mut numerator_aqi = 0.0;
    let mut numerator_humidity = 0.0;
    let mut numerator_pressure = 0.0;
    let mut numerator_conc = 0.0;
    let mut numerator_wind_speed = 0.0;
    let mut denominator = 0.0;

    // For condition, we might just take the closest one
    let mut closest_dist = f64::MAX;
    let mut closest_condition = None;
    let mut closest_wind_dir = None;

    for (station, dist) in stations {
        let w = 1.0 / dist.powf(p);
        
        if let Some(curr) = &station.current {
            if let Some(v) = curr.temperature { numerator_temp += v * w; }
            if let Some(v) = curr.aqi { numerator_aqi += (v as f64) * w; }
            if let Some(v) = curr.humidity { numerator_humidity += v * w; }
            if let Some(v) = curr.pressure { numerator_pressure += v * w; }
            
            // Extract PM2.5
            let pm25 = curr.pollutants.as_ref()
                .and_then(|p| p.iter().find(|x| x.name == "pm25"))
                .map(|x| x.concentration).unwrap_or(0.0);
            numerator_conc += pm25 * w;
            
            if let Some(wind) = &curr.wind {
                 if let Some(s) = wind.speed { numerator_wind_speed += s * w; }
            }

            if *dist < closest_dist {
                closest_dist = *dist;
                closest_condition = curr.condition.clone();
                if let Some(wind) = &curr.wind {
                    closest_wind_dir = wind.direction; // Direction is hard to avg due to 360 wrap
                }
            }
        }
        
        denominator += w;
    }
    
    if denominator == 0.0 {
        // Should not happen if stations is not empty
        return convert_raw(stations[0].0.current.as_ref().unwrap().clone());
    }

    CurrentWeather {
        condition: closest_condition,
        temperature: Some((numerator_temp / denominator).round()),
        humidity: Some((numerator_humidity / denominator).round() as u8),
        pressure: Some((numerator_pressure / denominator).round()),
        aqi: Some((numerator_aqi / denominator).round() as u32),
        concentration: Some((numerator_conc / denominator).round()),
        wind: Some(Wind {
            speed: Some((numerator_wind_speed / denominator).round()),
            direction: closest_wind_dir,
        }),
    }
}

fn convert_raw(raw: CurrentRaw) -> CurrentWeather {
    let pm25 = raw.pollutants.as_ref()
                .and_then(|p| p.iter().find(|x| x.name == "pm25"))
                .map(|x| x.concentration).unwrap_or(0.0);
                
    CurrentWeather {
        condition: raw.condition,
        temperature: raw.temperature,
        humidity: raw.humidity.map(|h| h as u8),
        pressure: raw.pressure,
        aqi: raw.aqi,
        concentration: Some(pm25),
        wind: raw.wind,
    }
}
